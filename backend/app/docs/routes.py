"""Serves the hand-maintained OpenAPI contract (backend/openapi.yaml) as
JSON, plus an interactive Swagger UI page for browsing it."""
import functools
import os

import yaml
from flask import Blueprint, jsonify
from flask_swagger_ui import get_swaggerui_blueprint

from app.config import API_PREFIX

OPENAPI_FILE = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))), "openapi.yaml")

docs_bp = Blueprint("docs", __name__)


@functools.lru_cache(maxsize=1)
def _load_openapi_spec(path, mtime_ns):
    """Parse the spec once per version of the file, not once per request:
    yaml.safe_load is pure Python and slow on this large file, so parsing
    on every unauthenticated request let a few clients tie up every
    worker. Keyed on the file's mtime so an edit still shows up without a
    restart."""
    with open(path) as f:
        return yaml.safe_load(f)


@docs_bp.route("/openapi.json", methods=["GET"])
def get_openapi_spec():
    spec = _load_openapi_spec(OPENAPI_FILE, os.stat(OPENAPI_FILE).st_mtime_ns)
    return jsonify(spec), 200


def build_swagger_ui_blueprint():
    return get_swaggerui_blueprint(
        base_url=f"{API_PREFIX}/docs",
        api_url=f"{API_PREFIX}/openapi.json",
        config={"app_name": "FlowDesk API"},
    )
