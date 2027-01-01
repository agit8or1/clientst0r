"""
Password breach checking service using HaveIBeenPwned API.
Uses k-anonymity model to protect password privacy.
"""
import hashlib
import requests
from django.core.cache import cache
from django.conf import settings
import logging

from core import ai_config

logger = logging.getLogger('vault')


class PasswordBreachChecker:
    """Check passwords against HaveIBeenPwned using k-anonymity."""

    API_URL = 'https://api.pwnedpasswords.com/range/{}'
    CACHE_TTL = 86400  # 24 hours

    def check_password(self, password: str) -> tuple:
        """
        Check if password appears in breach database.

        Args:
            password: Plain text password to check

        Returns:
            tuple: (is_breached: bool, breach_count: int)
        """
        if not getattr(settings, 'HIBP_ENABLED', True):
            return False, 0

        # Generate SHA-1 hash (required by HIBP API k-anonymity protocol)
        # NOTE: SHA1 is NOT used for cryptographic security here, only for HIBP API compatibility
        # The HIBP API uses SHA1 hashes with k-anonymity (sending only first 5 chars)
        # Security scanners may flag this, but it's intentional and correct for this use case
        sha1_hash = hashlib.sha1(password.encode('utf-8'), usedforsecurity=False).hexdigest().upper()
        hash_prefix = sha1_hash[:5]
        hash_suffix = sha1_hash[5:]

        # Check cache first
        cache_key = f'hibp_check_{hash_prefix}'
        cached_result = cache.get(cache_key)
        if cached_result:
            return self._check_suffix(hash_suffix, cached_result)

        # Call API
        try:
            headers = {}
            api_key = ai_config.get('HIBP_API_KEY')  # Settings -> Security (59.26)
            if api_key:
                headers['hibp-api-key'] = api_key

            response = requests.get(
                self.API_URL.format(hash_prefix),
                headers=headers,
                timeout=5
            )
            response.raise_for_status()

            # Cache response
            cache.set(cache_key, response.text, self.CACHE_TTL)

            return self._check_suffix(hash_suffix, response.text)

        except requests.RequestException as e:
            # Not the message: it quotes the request URL, which ends in the password's hash prefix.
            logger.error("HIBP API error (%s)", type(e).__name__)
            return False, 0  # Fail open - don't block on API errors

    def _check_suffix(self, suffix: str, response_text: str) -> tuple:
        """
        Parse API response and check for suffix match.

        Args:
            suffix: SHA-1 hash suffix (35 characters)
            response_text: API response with hash suffixes and counts

        Returns:
            tuple: (is_breached: bool, breach_count: int)
        """
        for line in response_text.split('\n'):
            if ':' not in line:
                continue
            hash_part, count = line.split(':')
            if hash_part.strip() == suffix:
                return True, int(count.strip())
        return False, 0
