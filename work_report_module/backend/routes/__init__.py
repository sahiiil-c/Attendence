from flask import Blueprint, jsonify

from ..context import host_db
from ..validators import ValidationError
from ...database.migrations import migrate
from . import admin_routes, intern_routes, page_routes


def create_blueprint():
    bp = Blueprint("work_report", __name__)

    @bp.before_request
    def _ensure_schema():
        migrate(host_db())          # host_db() first re-creates the attendance schema if the DB file was deleted

    @bp.errorhandler(ValidationError)
    def _validation(e):
        return jsonify(error=e.message), e.status

    intern_routes.register_routes(bp)
    admin_routes.register_routes(bp)
    page_routes.register_routes(bp)
    return bp
