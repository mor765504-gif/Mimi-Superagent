// Frozen chat_identity.v1 producer fixture; not native/backend evidence.
export const content='```mimi-ui\n<Card><Slider name="h" value="2"/><Button turn="Use {h}">go</Button><App><p>stable</p></App></Card>\n```';
export const event=(name,seq,extra={})=>({name,origin_session_id:'origin',payload:{session_id:'rotated',run_id:'run',message_id:'wire',seq,native_identity:'pending',...extra}});
export const binding={origin_session_id:'origin',session_id:'rotated',run_id:'run',stream_message_id:'wire',message_id:'native-42',native_identity:'verified'};
export function finish(store) {
 store.consume(event('assistant.completed',1,{content}));
 store.consume(event('run.completed',2));
}
