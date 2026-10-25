"""Existing CoreClient IPC adapter. Uses the separate owner-only host socket.

ui26_chat_feedback is a NEW implemented domain, pending I0 shared registration;
missing registration fails truthfully, with no local persistence fallback.
"""


class CoreChatFeedback:
    def __init__(self, client, selectors):
        self.client, self.selectors = client, dict(selectors)

    def _call(self, identity, operation, args):
        from server.shared.transport import ApiError
        if not identity or identity.get('authenticated') is not True:
            raise ApiError(401, 'AUTH_REQUIRED', '宿主身份缺失')
        selector = self.selectors.get((identity.get('principal'), identity.get('profile')))
        if not selector or args['session_id'] not in (identity.get('allowed_sessions') or []):
            raise ApiError(403, 'FEEDBACK_SCOPE_FORBIDDEN', '此身份无权评价此会话')
        # Only an opaque host-configured selector crosses IPC. Core re-resolves
        # its own trusted identity/session grants; browser claims are never copied.
        response = self.client.call('ui26_chat_feedback', dict(selector=selector, operation=operation, args=args))
        if isinstance(response, dict) and 'feedback_error' in response:
            error = response['feedback_error']
            raise ApiError(error['status'], error['code'], '评价未保存：' + error['code'])
        return response

    def get_chat_feedback(self, identity, session_id, message_ids):
        return self._call(identity, 'get_chat_feedback', dict(session_id=session_id, message_ids=message_ids))

    def set_chat_feedback(self, identity, session_id, message_id, rating, request_key, expected_version):
        return self._call(identity, 'set_chat_feedback', dict(session_id=session_id, message_id=message_id,
                          rating=rating, request_key=request_key, expected_version=expected_version))

    def get_chat_feedback_request(self, identity, session_id, message_id, request_key):
        return self._call(identity, 'get_chat_feedback_request', dict(session_id=session_id, message_id=message_id, request_key=request_key))
