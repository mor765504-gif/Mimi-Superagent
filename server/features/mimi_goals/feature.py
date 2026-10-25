"""Thin trusted-identity adapter. GoalsService and persistence live in Core."""
import sqlite3
from server.shared.transport import ApiError

BASE = '/api/features/mimi_goals'
MUTATIONS = {'create_goal', 'append_step', 'set_step_done', 'delete_goal', 'restore_goal'}


def register(app):
    def call(request, operation, payload):
        identity = request.auth
        if (identity.get('authenticated') is not True or
                not isinstance(identity.get('principal'), str) or not identity['principal'].strip()):
            raise ApiError(401, 'AUTH_REQUIRED', '需要已认证的宿主身份')
        service = app.services.get('mimi_goals')
        # A concrete adapter to the existing host Store, not an unbound custom API.
        if service is None and app.services.get('core_host') is not None:
            try:
                from assisthub_core.goals import GoalsService
            except ImportError as error:
                raise ApiError(503, 'GOALS_CORE_UNAVAILABLE', 'Core 目标模块尚未接入') from error
            service = GoalsService(app.services['core_host'].store)
        if service is None:
            raise ApiError(503, 'GOALS_CORE_UNAVAILABLE', 'Core 目标服务尚未连接')
        try:
            return service.call(operation, payload, identity)
        except PermissionError as error:
            raise ApiError(403, 'GOALS_FORBIDDEN', '无权操作这些目标') from error
        except ValueError as error:
            raise ApiError(400, 'GOALS_INVALID_INPUT', str(error)) from error
        except sqlite3.OperationalError as error:
            if 'no such table: mimi_goal' in str(error):
                raise ApiError(503, 'GOALS_SCHEMA_UNAVAILABLE', 'Core 目标迁移尚未接入') from error
            raise

    @app.route('GET', BASE + '/items')
    def items(request):
        unknown = set(request.query) - {'include_deleted'}
        values = request.query.get('include_deleted', ['0'])
        if unknown or len(values) != 1 or values[0] not in {'0', '1'}:
            raise ApiError(400, 'GOALS_INVALID_INPUT', 'include_deleted 只能是 0 或 1')
        return call(request, 'list_goals', {'include_deleted': values[0] == '1'})

    @app.route('GET', BASE + '/goal')
    def goal(request):
        values = request.query.get('goal_id', [])
        if set(request.query) != {'goal_id'} or len(values) != 1:
            raise ApiError(400, 'GOALS_INVALID_INPUT', '需要一个 goal_id')
        result = call(request, 'get_goal', {'goal_id': values[0]})
        return (404, result) if result['goal'] is None else result

    @app.route('GET', BASE + '/summary')
    def summary(request):
        if request.query:
            raise ApiError(400, 'GOALS_INVALID_INPUT', '摘要不接受身份或范围参数')
        return call(request, 'summary', {})

    @app.route('POST', BASE + '/command')
    def command(request):
        body = request.json
        if (not isinstance(body, dict) or set(body) != {'operation', 'args'} or
                not isinstance(body['operation'], str) or body['operation'] not in MUTATIONS or not isinstance(body['args'], dict)):
            raise ApiError(400, 'GOALS_INVALID_INPUT', '需要目标命令和参数')
        return call(request, body['operation'], body['args'])
