// Deterministic input only. Driving the normal-entry target is a separate integration gate.
export const sizes=Object.freeze([10000,50000,100000]);
export const rates=Object.freeze([50,200]);
export function makeScenario(size,rate) {
  if (!sizes.includes(size)||!rates.includes(rate)) throw new RangeError('unsupported required scenario');
  const ui='\n```mimi-ui\n<Card title="工作量"><Slider name="hours" min="0" max="100" value="25"/><Choice name="plan" options="轻量|完整"/><Checklist name="steps"><Item>保留草稿</Item><Item>确认后保存</Item></Checklist><Bars><Bar label="进度" value="25"/></Bars><Actions><Button turn="使用 {hours}">继续</Button></Actions></Card>\n```\n';
  const prefix='# 开始\n'+ui+'\n补充文字\n'+ui;
  const filler='追加内容与代理对 😀 mixed Markdown\n';
  const text=prefix+filler.repeat(Math.ceil(size/filler.length));
  let content=text.slice(0,size);
  // Preserve exact UTF-16 size while keeping final authoritative text valid Unicode.
  if(/[\uD800-\uDBFF]$/.test(content))content=content.slice(0,-1)+'x';
  const chunks=[];
  // 100 events per workload, including surrogate/fence/attribute boundaries at the start.
  const cuts=[1,3,7,12,20,33,50,70,100,150];
  let offset=0;
  for (const end of cuts) { chunks.push(content.slice(offset,end));offset=end; }
  const width=Math.ceil((size-offset)/90);
  while(offset<size){chunks.push(content.slice(offset,offset+width));offset+=width;}
  return {history:Array.from({length:200},(_,i)=>({id:`history-${i}`,content:`历史消息 ${i+1}\n${ui}`})),content,chunks,
    schedule:chunks.map((delta,i)=>({event_id:i,at_ms:i*1000/rate,delta})),rate,size,
    finalCorrection:content.replace('工作量','最终工作量'),
    scope:'fixture input only; requires normal-entry mount, all flags true and observer coverage before metrics acceptance'};
}
