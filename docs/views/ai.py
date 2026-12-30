"""AI documentation assistant (OPTIONAL AI): generate, enhance, validate, template lookup.

docs.views.ai: moved verbatim from docs/views.py (roadmap 153.71).
"""
from core.error_responses import public_error
from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.contrib import messages
from django.http import JsonResponse
from django.views.decorators.http import require_http_methods
from core.middleware import get_request_organization
from core.ai_gate import require_ai_enabled_json
from ..models import Document
from .common import _template_reach_q
from .documents import _docs_ai_ready


# AI Documentation Features

@login_required
def ai_assistant(request):
    """
    AI Documentation Assistant - Generate documentation from prompts with templates.
    """
    from ..services.ai_documentation_generator import DOCUMENTATION_TEMPLATES
    # Both the master switch and a configured provider, same as every other
    # AI surface — this page used to ask only about the provider.
    ai_ok, ai_message = _docs_ai_ready()
    if not ai_ok:
        messages.error(request, ai_message)
        return redirect('docs:document_list')
    provider_name = ai_message
    has_ai = True

    return render(request, 'docs/ai_assistant.html', {
        'templates': DOCUMENTATION_TEMPLATES,
        'has_ai': has_ai,
        'provider_name': provider_name,
    })


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_generate(request):
    """
    Generate documentation using AI.

    The master switch is enforced by the decorator: before v3.17.569 this
    endpoint checked only that a provider was configured, so turning AI off
    in Settings left it generating (and spending) as before.
    """
    from ..services.ai_documentation_generator import AIDocumentationGenerator
    from ..services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        prompt = data.get('prompt', '')
        template_type = data.get('template_type')
        context = data.get('context')
        output_format = data.get('output_format', 'markdown')  # 'markdown' or 'html'

        if not prompt:
            return JsonResponse({
                'success': False,
                'error': 'Prompt is required'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request), user=request.user)
        result = generator.generate_documentation(prompt, template_type, context, output_format)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_enhance(request):
    """
    Enhance existing documentation using AI.
    """
    from ..services.ai_documentation_generator import AIDocumentationGenerator
    from ..services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        title = data.get('title', '')
        content = data.get('content', '')
        enhancement_type = data.get('enhancement_type', 'grammar')
        output_format = data.get('output_format', 'markdown')  # 'markdown' or 'html'
        custom_prompt = data.get('custom_prompt', '').strip()

        if not content:
            return JsonResponse({
                'success': False,
                'error': 'Content is required'
            }, status=400)

        if enhancement_type == 'custom' and not custom_prompt:
            return JsonResponse({
                'success': False,
                'error': 'Please enter a custom prompt.'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request), user=request.user)
        result = generator.enhance_documentation(title, content, enhancement_type, output_format, custom_prompt)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_ai_enabled_json
@require_http_methods(['POST'])
def ai_validate(request):
    """
    Validate documentation quality using AI.
    """
    from ..services.ai_documentation_generator import AIDocumentationGenerator
    from ..services.llm_providers import is_llm_configured
    import json

    has_ai, provider_name = is_llm_configured()
    if not has_ai:
        return JsonResponse({
            'success': False,
            'error': f'LLM provider is not configured. Please configure {provider_name} in Settings → AI.'
        }, status=400)

    try:
        data = json.loads(request.body)
        content = data.get('content', '')

        if not content:
            return JsonResponse({
                'success': False,
                'error': 'Content is required'
            }, status=400)

        generator = AIDocumentationGenerator(organization=get_request_organization(request), user=request.user)
        result = generator.validate_documentation(content)

        return JsonResponse(result)

    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)


@login_required
@require_http_methods(['GET'])
def api_get_template(request, template_id):
    """
    API endpoint to fetch template data for auto-loading.
    Returns template content as JSON.
    """
    org = get_request_organization(request)

    try:
        # Org templates of the selected customer and the global templates this
        # requester may use (117.49: customer users only those shared with them).
        template = Document.objects.filter(_template_reach_q(request, org)).distinct().get(
            id=template_id,
            is_template=True
        )

        return JsonResponse({
            'success': True,
            'title': template.title,
            'body': template.body,
            'content_type': template.content_type,
        })

    except Document.DoesNotExist:
        return JsonResponse({
            'success': False,
            'error': 'Template not found'
        }, status=404)
    except Exception as e:
        return JsonResponse({
            'success': False,
            'error': public_error(e, 'The request failed')
        }, status=500)
