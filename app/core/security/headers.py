"""Security headers middleware for SACCO platform."""
from starlette.middleware.base import BaseHTTPMiddleware, RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import Response

from app.core.config import get_settings


class SecurityHeadersMiddleware(BaseHTTPMiddleware):
    """Middleware to inject security headers on all responses.

    Sets:
    - X-Content-Type-Options: nosniff
    - X-Frame-Options: DENY
    - Permissions-Policy: geolocation=(), camera=(), microphone=(), payment=()
    - Content-Security-Policy: (varies by path and environment)
    - Strict-Transport-Security: (production only)
    """

    async def dispatch(
        self, request: Request, call_next: RequestResponseEndpoint
    ) -> Response:
        response = await call_next(request)

        # Always set these headers
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Permissions-Policy"] = "geolocation=(), camera=(), microphone=(), payment=()"

        # Read settings fresh on every dispatch (important for testing)
        settings = get_settings()

        # Set CSP unless skipped on exact docs paths in non-production
        csp_value = "default-src 'none'; style-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'"
        should_skip_csp = (
            settings.app_env != "production"
            and request.url.path in {"/docs", "/redoc", "/openapi.json"}
        )
        if not should_skip_csp:
            response.headers["Content-Security-Policy"] = csp_value

        # Set HSTS in production
        if settings.app_env == "production":
            response.headers["Strict-Transport-Security"] = "max-age=31536000; includeSubDomains"

        return response
