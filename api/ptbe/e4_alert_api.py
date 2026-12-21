"""Cookie/CSRF guarded E4 alert settings and incident view."""
from fastapi import Request, Header
from pydantic import BaseModel, Field
from .e4_admin_alert import AlertRejected


class Save(BaseModel):
    expected_revision: int = Field(ge=0)
    recipient: str = Field(min_length=3,max_length=254)
    enabled: bool


def register_alert_routes(app, service, actor, verify_csrf, require_same_origin, ApiError):
    prefix='/api/v1/ops/admin-alerts'
    def subject(request,write=False):
        value=actor(request)
        if value.get('_auth_method')!='cookie': raise ApiError(403,'ACCESS_DENIED','需要管理员会话')
        if write:
            require_same_origin(request)
            verify_csrf(request,value)
        return value['id']
    def run(fn):
        try: return fn()
        except AlertRejected as exc:
            code=str(exc)
            if code=='forbidden': raise ApiError(403,'ACCESS_DENIED','无权管理告警') from exc
            if code=='hidden': raise ApiError(404,'RESOURCE_NOT_FOUND','资源不存在') from exc
            if code=='conflict': raise ApiError(409,'STATE_CONFLICT','告警设置版本冲突') from exc
            if code in ('ledger_missing','ledger_unsafe'): raise ApiError(503,'AUTHORITY_UNAVAILABLE','告警账本不可用') from exc
            raise ApiError(422,'VALIDATION_FAILED','告警设置无效') from exc
    @app.get(prefix+'/settings')
    def settings(request:Request): return run(lambda:service.settings(subject(request)))
    @app.put(prefix+'/settings')
    def save(payload:Save,request:Request,key:str=Header(alias='Idempotency-Key')):
        return run(lambda:service.save(subject(request,True),payload.expected_revision,payload.recipient,payload.enabled,key))
    @app.get(prefix+'/events')
    def events(request:Request): return {'items':run(lambda:service.list_events(subject(request)))}
    @app.get(prefix+'/events/{event_id}')
    def detail(event_id:str,request:Request): return run(lambda:service.detail(subject(request),event_id))
    @app.post(prefix+'/events/{event_id}/ack')
    def acknowledge(event_id:str,request:Request): return run(lambda:service.acknowledge(subject(request,True),event_id))
