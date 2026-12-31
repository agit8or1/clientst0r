"""
AI Endpoint Abuse Controls for Anthropic API.
Provides cost protection, PII redaction, request size limits, and spend tracking.
"""
import logging
import re
from decimal import Decimal

from django.conf import settings
from django.http import HttpResponse, JsonResponse
from django.urls import Resolver404, resolve
from django.utils import timezone

from core import shared_counter

logger = logging.getLogger('core')


# Every endpoint that reaches an LLM provider, by `namespace:name`. The PSA
# AI endpoints are listed too: they carry their own token quota in
# `psa_ai.services.guardrails`, and the request caps here sit on top of it.
# Not listed: service_intelligence:response_review, which checks a draft without
# AI too and has limits of its own (service_intelligence/limits.py), and
# scheduled work, which has no user.
AI_ENDPOINT_NAMES = frozenset({
    'assets:asset_ai_doc',
    'docs:ai_generate',
    'docs:ai_enhance',
    'docs:ai_validate',
    'docs:ai_review_import',
    'locations:generate_floor_plan',
    'locations:import_property_from_url',
    'psa_ai:generate_reply',
    'psa_ai:generate_actions',
    'psa_ai:generate_triage',
    'psa_ai:generate_handoff',
    'psa_ai:assist_submit',
    'psa_ai:troubleshoot_ticket',
    'psa_ai:troubleshoot_device',
    'advisor:finding_explain',
    'customer360:intelligence_run',
    'service_intelligence:closure_ai_review',
    'service_intelligence:communication_report',
    'service_intelligence:knowledge',
    'service_intelligence:resolution_generate',
    'service_intelligence:response_rewrite',
    'service_intelligence:workflow_propose',
    'threat_exposure:ai_assist',
    'threat_exposure:ai_generate',
    'threat_exposure:ti_ai_generate',
    'threat_exposure:ti_org_ai_generate',
    'crypto_security:ai_new',
    'security_alerts:incident_ai_summarize',
    'vehicles:receipt_ocr_extract',
    'api_mobile:ocr_receipt',
    'api_mobile:receipts',
})


# Full URL resolution costs ~120us on a miss, which is pure waste on the
# static files and ordinary pages that make up almost every request. These
# prefixes are the cheap first pass; anything matching one is then resolved
# properly. `test_every_named_endpoint_sits_under_a_known_prefix` checks the
# two stay in step, so the fast path can never quietly exclude an endpoint.
AI_PATH_PREFIXES = (
    '/api/',
    '/assets/',
    '/crypto-security/',
    '/customers/360/',
    '/docs/',
    '/locations/',
    '/psa/',
    '/reports/advisor/',
    '/security/',
    '/service-intelligence/',
    '/threat-exposure/',
    '/vehicles/',
)


def _counters():
    """The request and spend counters live in the shared counter cache
    ('ratelimit', one store for every worker, config/settings.py). In the
    per-process default cache each worker counted on its own, so a daily cap
    was multiplied by the number of workers (153.80)."""
    from core.proxy_headers import shared_counter_cache
    return shared_counter_cache()


def _request_org(request):
    """The org to attribute this call to.

    `CurrentOrganizationMiddleware` sets `current_organization`; this file
    used to read `request.organization`, which nothing has ever set, so both
    org-level caps were skipped even on a request that matched.
    """
    from core.middleware import get_request_organization

    return get_request_organization(request)


def record_ai_spend(user, organization, amount):
    """Record real spend against today's caps.

    For callers that know what a generation actually cost. Amounts are USD
    and accumulate for 24 hours, against the same keys `_check_limits` reads.
    """
    ttl = 86400
    amount = Decimal(str(amount))
    if user is not None:
        shared_counter.add_amount(f'ai_spend_user_{user.id}_today', amount, ttl)
    if organization is not None:
        shared_counter.add_amount(f'ai_spend_org_{organization.id}_today', amount, ttl)


BURST_MESSAGE = 'Too many AI requests in a short time. Wait a minute and try again.'
# Set on a request whose view counted the AI call itself (token sign-in).
COUNTED_ATTR = '_ai_request_counted'


def burst_exceeded(user) -> bool:
    """Count one AI request of this minute; True when over the per-minute limit
    (Settings -> PSA (AI), "generations per user per minute"; 0 = no limit).
    Counted before the call, so requests sent at once cannot overshoot."""
    from core.models import SystemSetting
    limit = SystemSetting.get_settings_for_request().psa_ai_per_user_rate_per_min
    if not limit:
        return False
    return shared_counter.hit(f'ai_burst_user_{user.pk}', 60) > limit


def count_ai_request(user, organization):
    """Add one request to today's per-user and per-customer counters."""
    ttl = 86400
    shared_counter.add_amount(f'ai_requests_user_{user.id}_today', 1, ttl)   # atomic between workers (153.84)
    if organization is not None:
        shared_counter.add_amount(f'ai_requests_org_{organization.id}_today', 1, ttl)


def reserve_ai_request(request, organization=None) -> str:
    """For views that authenticate inside the view (mobile tokens), where the
    middleware sees no user: '' and the request is counted, or the reason it
    is refused. The same counters and limits as the middleware."""
    user = request.user
    django_request = getattr(request, '_request', request)
    setattr(django_request, COUNTED_ATTR, True)
    if burst_exceeded(user):
        return BURST_MESSAGE
    refusal = AIAbuseControlMiddleware(None).limit_refusal(user, organization)
    if refusal:
        return refusal['error']
    count_ai_request(user, organization)
    return ''


class AIAbuseControlMiddleware:
    """
    Middleware to protect AI endpoints from abuse.
    - Per-minute and per-day request limits per user, per-day limits per customer
    - Spend caps, for calls whose cost is known (record_ai_spend)
    - Logs usage
    Prompt size, token budget and the audit entry are handled where the text is
    known: docs.services.ai_guard and psa_ai.services.
    """

    def __init__(self, get_response):
        self.get_response = get_response

        # Configuration (can be overridden via settings)
        self.max_daily_requests_per_user = getattr(settings, 'AI_MAX_DAILY_REQUESTS_PER_USER', 100)
        self.max_daily_requests_per_org = getattr(settings, 'AI_MAX_DAILY_REQUESTS_PER_ORG', 1000)
        self.max_daily_spend_per_user = Decimal(str(getattr(settings, 'AI_MAX_DAILY_SPEND_PER_USER', 10.00)))  # USD
        self.max_daily_spend_per_org = Decimal(str(getattr(settings, 'AI_MAX_DAILY_SPEND_PER_ORG', 100.00)))  # USD

        # Which endpoints this covers is decided by resolved URL name, not by
        # hand-typed path prefixes — see AI_ENDPOINT_NAMES.

    def __call__(self, request):
        # Check if this is an AI endpoint
        # Reading such a page sends nothing to a provider.
        if request.method in ('GET', 'HEAD', 'OPTIONS') or not self._is_ai_endpoint(request.path):
            return self.get_response(request)

        # This middleware caps usage; it does not authenticate. It used to
        # refuse an unauthenticated caller with 401 here, which was harmless
        # only because `_is_ai_endpoint` never matched anything. Once matching
        # started working in v3.17.569 that line began rejecting every
        # token-authenticated API client: `api_mobile` authenticates with an
        # `Authorization: Token ...` header that DRF resolves inside the view,
        # so `request.user` is still anonymous out here. The mobile receipt
        # scanner got a 401 before its view ever ran.
        #
        # An anonymous-at-this-point request is therefore passed through and
        # left to the view's own authentication to accept or refuse.
        if not getattr(request, 'user', None) or not request.user.is_authenticated:
            response = self.get_response(request)
            # DRF has populated request.user by now, so a token client's call
            # is still recorded, unless the view already counted it
            # (reserve_ai_request).
            if self._reached_provider(response) and not getattr(request, COUNTED_ATTR, False):
                self._track_usage(request, response)
            return response

        # Check request limits
        if burst_exceeded(request.user):
            logger.warning('User %s exceeded the AI requests per minute', request.user.pk)
            return self._refuse(request, {'error': BURST_MESSAGE})
        limit_check = self._check_limits(request)
        if limit_check:
            return limit_check  # Return error response

        # Process request
        response = self.get_response(request)

        if self._reached_provider(response):
            self._track_usage(request, response)

        return response

    @staticmethod
    def _reached_provider(response):
        """Everything except a refusal by the view (4xx). Form pages answer
        with a redirect and a failed call with a 5xx; both may have cost money."""
        return not 400 <= response.status_code < 500

    @staticmethod
    def _refuse(request, payload):
        """429: plain text for a submitted form, JSON for scripts."""
        payload = {'success': False, **payload}
        if 'text/html' in request.headers.get('Accept', ''):
            return HttpResponse(payload['error'], status=429, content_type='text/plain')
        return JsonResponse(payload, status=429)

    def _is_ai_endpoint(self, path):
        """Whether this path is one of the AI endpoints, by resolved URL name.

        Matching used to be a list of two hand-typed path prefixes, and both
        were wrong: `/locations/generate-floorplan/` is spelled
        `/locations/<id>/generate-floor-plan/`, and `/api/ai/` is not a route
        this project has ever had. `_is_ai_endpoint` therefore never returned
        True, and the whole middleware fell through on every request — no
        request cap, no spend cap, no usage recorded, for the entire life of
        the file.

        Resolving the name instead means a route can be re-spelled without
        disarming the control, and `test_every_named_ai_endpoint_resolves`
        fails loudly if one is renamed or removed.
        """
        if not path.startswith(AI_PATH_PREFIXES):
            return False
        try:
            match = resolve(path)
        except Resolver404:
            return False
        return match.view_name in AI_ENDPOINT_NAMES

    def _check_limits(self, request):
        """The 429 answer when the user or customer is over a limit, else None."""
        refusal = self.limit_refusal(request.user, _request_org(request))
        return self._refuse(request, refusal) if refusal else None

    def limit_refusal(self, user, org):
        """What to answer when `user` or `org` is over a daily limit, else None."""

        # Check user request count
        user_cache_key = f'ai_requests_user_{user.id}_today'
        user_requests = _counters().get(user_cache_key, 0)

        if user_requests >= self.max_daily_requests_per_user:
            logger.warning(f'User {user.username} exceeded daily AI request limit: {user_requests}/{self.max_daily_requests_per_user}')
            return {
                'error': 'Daily AI request limit exceeded',
                'limit': self.max_daily_requests_per_user,
                'used': user_requests,
                'reset_in_hours': self._get_hours_until_reset()
            }

        # Check org request count
        if org:
            org_cache_key = f'ai_requests_org_{org.id}_today'
            org_requests = _counters().get(org_cache_key, 0)

            if org_requests >= self.max_daily_requests_per_org:
                logger.warning(f'Organization {org.slug} exceeded daily AI request limit: {org_requests}/{self.max_daily_requests_per_org}')
                return {
                    'error': 'Organization daily AI request limit exceeded',
                    'limit': self.max_daily_requests_per_org,
                    'used': org_requests,
                    'reset_in_hours': self._get_hours_until_reset()
                }

        # Spend is only enforced for callers that report a real cost through
        # `record_ai_spend()`. The middleware sees a response, not a token
        # count, so it never invents one; a caller that reports nothing is
        # bounded by the request caps above. The PSA AI path has its own,
        # finer-grained token ceiling in `psa_ai.services.guardrails`.
        user_spend_key = f'ai_spend_user_{user.id}_today'
        user_spend = Decimal(str(_counters().get(user_spend_key, 0)))

        if user_spend >= self.max_daily_spend_per_user:
            logger.warning(f'User {user.username} exceeded daily AI spend limit: ${user_spend}/${self.max_daily_spend_per_user}')
            return {
                'error': 'Daily AI spend limit exceeded',
                'limit': float(self.max_daily_spend_per_user),
                'used': float(user_spend),
                'reset_in_hours': self._get_hours_until_reset()
            }

        # Check org spend
        if org:
            org_spend_key = f'ai_spend_org_{org.id}_today'
            org_spend = Decimal(str(_counters().get(org_spend_key, 0)))

            if org_spend >= self.max_daily_spend_per_org:
                logger.warning(f'Organization {org.slug} exceeded daily AI spend limit: ${org_spend}/${self.max_daily_spend_per_org}')
                return {
                    'error': 'Organization daily AI spend limit exceeded',
                    'limit': float(self.max_daily_spend_per_org),
                    'used': float(org_spend),
                    'reset_in_hours': self._get_hours_until_reset()
                }

        return None  # No limits exceeded

    def _track_usage(self, request, response):
        """Track AI usage for billing and rate limiting."""
        user = getattr(request, 'user', None)
        if user is None or not user.is_authenticated:
            # Nothing to attribute the call to — a view that authenticates
            # internally may still leave request.user anonymous.
            return
        org = _request_org(request)

        count_ai_request(user, org)

        logger.info(f'AI request: user={user.username}, org={org.slug if org else "none"}, path={request.path}')

    def _get_hours_until_reset(self):
        """Calculate hours until daily limit resets."""
        from datetime import timedelta
        now = timezone.localtime()
        tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
        delta = tomorrow - now
        return round(delta.total_seconds() / 3600, 1)


class PIIRedactor:
    """
    Redact PII from AI prompts before sending to Anthropic.
    Detects and masks: emails, phone numbers, SSNs, credit cards, API keys, tokens.
    """

    # Regex patterns for PII detection
    EMAIL_PATTERN = re.compile(r'\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Z|a-z]{2,}\b')
    PHONE_PATTERN = re.compile(r'\b\d{3}[-.]?\d{3}[-.]?\d{4}\b')
    SSN_PATTERN = re.compile(r'\b\d{3}-\d{2}-\d{4}\b')
    CREDIT_CARD_PATTERN = re.compile(r'\b\d{4}[\s-]?\d{4}[\s-]?\d{4}[\s-]?\d{4}\b')
    API_KEY_PATTERN = re.compile(r'\b[A-Za-z0-9]{32,}\b')  # Generic long alphanumeric strings

    @classmethod
    def redact(cls, text, redact_emails=True, redact_phones=True, redact_ssns=True,
               redact_credit_cards=True, redact_api_keys=False):
        """
        Redact PII from text.

        Args:
            text: Input text to redact
            redact_emails: Redact email addresses
            redact_phones: Redact phone numbers
            redact_ssns: Redact SSNs
            redact_credit_cards: Redact credit card numbers
            redact_api_keys: Redact long alphanumeric strings (may have false positives)

        Returns:
            Redacted text with PII replaced by [REDACTED_*] placeholders
        """
        if not text:
            return text

        redacted = text

        if redact_emails:
            redacted = cls.EMAIL_PATTERN.sub('[REDACTED_EMAIL]', redacted)

        if redact_phones:
            redacted = cls.PHONE_PATTERN.sub('[REDACTED_PHONE]', redacted)

        if redact_ssns:
            redacted = cls.SSN_PATTERN.sub('[REDACTED_SSN]', redacted)

        if redact_credit_cards:
            redacted = cls.CREDIT_CARD_PATTERN.sub('[REDACTED_CARD]', redacted)

        if redact_api_keys:
            # Be careful with this - may have false positives
            redacted = cls.API_KEY_PATTERN.sub('[REDACTED_KEY]', redacted)

        return redacted

    @classmethod
    def check_for_pii(cls, text):
        """
        Check if text contains PII (without redacting).

        Returns:
            dict with boolean flags for each PII type detected
        """
        return {
            'has_email': bool(cls.EMAIL_PATTERN.search(text)),
            'has_phone': bool(cls.PHONE_PATTERN.search(text)),
            'has_ssn': bool(cls.SSN_PATTERN.search(text)),
            'has_credit_card': bool(cls.CREDIT_CARD_PATTERN.search(text)),
            'has_api_key': bool(cls.API_KEY_PATTERN.search(text)),
        }


def get_ai_usage_stats(user=None, organization=None):
    """
    Get current AI usage statistics for a user or organization.

    Args:
        user: User instance
        organization: Organization instance

    Returns:
        dict with usage stats (requests, spend, limits)
    """
    stats = {}

    if user:
        user_cache_key = f'ai_requests_user_{user.id}_today'
        user_spend_key = f'ai_spend_user_{user.id}_today'

        stats['user'] = {
            'requests_used': _counters().get(user_cache_key, 0),
            'requests_limit': getattr(settings, 'AI_MAX_DAILY_REQUESTS_PER_USER', 100),
            'spend_used': float(_counters().get(user_spend_key, 0)),
            'spend_limit': float(getattr(settings, 'AI_MAX_DAILY_SPEND_PER_USER', 10.00)),
        }

    if organization:
        org_cache_key = f'ai_requests_org_{organization.id}_today'
        org_spend_key = f'ai_spend_org_{organization.id}_today'

        stats['organization'] = {
            'requests_used': _counters().get(org_cache_key, 0),
            'requests_limit': getattr(settings, 'AI_MAX_DAILY_REQUESTS_PER_ORG', 1000),
            'spend_used': float(_counters().get(org_spend_key, 0)),
            'spend_limit': float(getattr(settings, 'AI_MAX_DAILY_SPEND_PER_ORG', 100.00)),
        }

    return stats
