"""A tiny FastAPI-style layer on top of Starlette.

YouDown only needs decorators, path/query parameters and HTTP errors. Using
plain Starlette keeps every dependency pure Python, so the same server runs
inside the Android app (no pydantic-core / Rust extension) and the desktop
exe gets smaller.
"""
import inspect

from starlette.applications import Starlette
from starlette.exceptions import HTTPException as _StarletteHTTPException
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, Response, StreamingResponse  # noqa: F401
from starlette.routing import Route
from starlette.staticfiles import StaticFiles  # noqa: F401

__all__ = ["App", "HTTPException", "Request", "FileResponse", "JSONResponse", "Response",
           "StreamingResponse", "StaticFiles"]


class HTTPException(Exception):
    def __init__(self, status_code: int, detail: str = ""):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail or {400: "Bad request", 403: "Forbidden", 404: "Not found"}.get(status_code, "Error")


def _convert(value, annotation, default):
    target = annotation if annotation is not inspect.Parameter.empty else type(default) if default not in (None, inspect.Parameter.empty) else str
    if target is bool:
        return value.lower() in ("1", "true", "yes", "on")
    try:
        return target(value)
    except (TypeError, ValueError):
        raise HTTPException(422, "Invalid value")


def _endpoint(fn):
    sig = inspect.signature(fn)

    async def handler(request: Request):
        try:
            return await _call(request)
        except HTTPException as e:
            return JSONResponse({"detail": e.detail}, status_code=e.status_code)

    async def _call(request: Request):
        kwargs = {}
        for name, p in sig.parameters.items():
            if p.annotation is Request or name == "request":
                kwargs[name] = request
            elif name in request.path_params:
                kwargs[name] = _convert(request.path_params[name], p.annotation, p.default)
            elif name in request.query_params:
                kwargs[name] = _convert(request.query_params[name], p.annotation, p.default)
            elif p.default is not inspect.Parameter.empty:
                kwargs[name] = p.default
            else:
                return JSONResponse({"detail": f"Missing parameter: {name}"}, status_code=422)
        result = fn(**kwargs)
        if inspect.isawaitable(result):
            result = await result
        if isinstance(result, Response):
            return result
        return JSONResponse(result)

    return handler


class App(Starlette):
    def __init__(self, **_ignored):
        super().__init__()

        async def http_error(request, exc):
            return JSONResponse({"detail": exc.detail}, status_code=exc.status_code)
        self.add_exception_handler(_StarletteHTTPException, http_error)

    def _route(self, path, methods):
        def deco(fn):
            # keep explicit routes in front of mounts (static files are mounted at "/")
            routes = self.router.routes
            idx = next((i for i, r in enumerate(routes) if not isinstance(r, Route)), len(routes))
            routes.insert(idx, Route(path, _endpoint(fn), methods=methods))
            return fn
        return deco

    def get(self, path):
        return self._route(path, ["GET", "HEAD"])

    def post(self, path):
        return self._route(path, ["POST"])

    def delete(self, path):
        return self._route(path, ["DELETE"])

    def middleware(self, kind="http"):
        def deco(fn):
            self.add_middleware(BaseHTTPMiddleware, dispatch=fn)
            return fn
        return deco
