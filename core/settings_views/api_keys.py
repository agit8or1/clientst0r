"""API key validation endpoints.

core.settings_views.api_keys: moved verbatim from core/settings_views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.contrib.auth.decorators import login_required, user_passes_test
from django.views.decorators.http import require_POST
from .common import is_superuser, logger
from .ai import _saved_ai_key


# ============================================================================
# API Key Validation Endpoints
# ============================================================================

@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_anthropic_key(request):
    """Validate Anthropic API key via AJAX."""
    from django.http import JsonResponse
    from ..services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = (data.get('api_key') or '').strip() or _saved_ai_key('ANTHROPIC_API_KEY')

        success, message, details = APIKeyValidator.validate_anthropic(api_key)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Anthropic key: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_google_maps_key(request):
    """Validate Google Maps API key via AJAX."""
    from django.http import JsonResponse
    from ..services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = (data.get('api_key') or '').strip() or _saved_ai_key('GOOGLE_MAPS_API_KEY')

        success, message, details = APIKeyValidator.validate_google_maps(api_key)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Google Maps key: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_twilio_credentials(request):
    """Validate Twilio credentials via AJAX."""
    from django.http import JsonResponse
    from ..services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        account_sid = data.get('account_sid', '')
        auth_token = data.get('auth_token', '')

        success, message, details = APIKeyValidator.validate_twilio(account_sid, auth_token)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Twilio credentials: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)


@login_required
@user_passes_test(is_superuser)
@require_POST
def validate_vonage_credentials(request):
    """Validate Vonage credentials via AJAX."""
    from django.http import JsonResponse
    from ..services.api_key_validator import APIKeyValidator
    import json

    try:
        data = json.loads(request.body)
        api_key = data.get('api_key', '')
        api_secret = data.get('api_secret', '')

        success, message, details = APIKeyValidator.validate_vonage(api_key, api_secret)

        return JsonResponse({
            'success': success,
            'message': message,
            'details': details
        })

    except Exception as e:
        logger.error(f"Error validating Vonage credentials: {e}")
        return JsonResponse({
            'success': False,
            'message': public_error(e, 'Validation error', log=logger),
            'details': {}
        }, status=500)
