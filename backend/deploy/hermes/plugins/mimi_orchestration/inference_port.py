"""Restricted AGY infer_once port. No execution tools, shell or pooled context."""
import asyncio
import json
import math
import os
from pathlib import Path
import stat


class AgyInferencePort:
    def __init__(self, name, socket_path, model, owner_uid, authorize, *, timeout=120):
        if (not isinstance(name,str) or not name or not isinstance(model,str) or not model
                or not Path(socket_path).is_absolute() or type(owner_uid) is not int
                or owner_uid < 0 or not callable(authorize) or type(timeout) not in (int,float)
                or not math.isfinite(timeout) or not 0 < timeout <= 300):
            raise ValueError('explicit_inference_binding_required')
        self.name,self.path,self.model,self.owner_uid=name,Path(socket_path),model,owner_uid
        self.authorize,self.timeout=authorize,timeout

    def _require(self, context):
        if (not isinstance(context,dict) or not context.get('principal_ref')
                or not context.get('scope_ref') or self.authorize(dict(context),self.name) is not True):
            raise PermissionError('inference_not_authorized')

    async def infer(self, context, prompt, schema):
        self._require(context)
        if not isinstance(prompt,str) or not prompt.strip() or not isinstance(schema,dict) or schema.get('type')!='object':
            raise ValueError('inference_input_invalid')
        info=self.path.lstat()
        if (not stat.S_ISSOCK(info.st_mode) or info.st_uid!=self.owner_uid
                or info.st_mode & 0o002):
            raise PermissionError('inference_socket_identity_mismatch')
        payload=(json.dumps(dict(op='infer_once',model=self.model,schema=schema,
            prompt=prompt,timeout=self.timeout),ensure_ascii=False,allow_nan=False)+'\n').encode()
        if len(payload)>1048576:raise ValueError('inference_input_too_large')
        writer=None
        try:
            async with asyncio.timeout(self.timeout):
                reader,writer=await asyncio.open_unix_connection(str(self.path),limit=1048576)
                # File ownership is a locator check, not authentication of the
                # connected peer. Reuse the host's Linux/macOS kernel-UID port.
                from deploy.hermes.ui26_connections_bridge import peer_uid
                if peer_uid(writer.get_extra_info('socket')) != self.owner_uid:
                    raise PermissionError('inference_peer_identity_mismatch')
                self._require(context)
                writer.write(payload);await writer.drain()
                pending=asyncio.create_task(reader.readline())
                try:
                    while not pending.done():
                        await asyncio.wait({pending},timeout=.1)
                        self._require(context)
                    raw=await pending
                finally:
                    if not pending.done():pending.cancel()
                    await asyncio.gather(pending,return_exceptions=True)
                if not raw or len(raw)>1048576:raise ValueError('inference_reply_invalid')
                value=json.loads(raw)
                if not isinstance(value,dict) or type(value.get('ok')) is not bool:
                    raise ValueError('inference_reply_invalid')
                if value['ok']:
                    if value.get('model')!=self.model:raise ValueError('inference_model_mismatch')
                    if not isinstance(value.get('text'),str) and not isinstance(value.get('structured'),dict):
                        raise ValueError('inference_result_missing')
                self._require(context)
                return value
        finally:
            if writer is not None:
                writer.close()
                try:await writer.wait_closed()
                except (OSError,ConnectionError):pass
