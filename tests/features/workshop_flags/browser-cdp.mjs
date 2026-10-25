// Test-only CDP observer. Node's built-in WebSocket, assigned private port only.
import {writeFile} from 'node:fs/promises';
import {setTimeout as pause} from 'node:timers/promises';
const [port,out] = process.argv.slice(2);
if(port!=='18519') throw new Error('U21 assigned CDP port required');
let socket,seq=0;
const pending=new Map();
const call=(method,params={})=>new Promise((resolve,reject)=>{
 const id=++seq;pending.set(id,{resolve,reject});socket.send(JSON.stringify({id,method,params}));
});
try {
 let page;
 for(let n=0;n<200;n++) {
  try {page=(await (await fetch(`http://127.0.0.1:${port}/json/list`)).json()).find(p=>p.type==='page' && p.url.startsWith('http://127.0.0.1:18510/'));} catch {}
  if(page)break;await pause(50);
 }
 if(!page)throw new Error('private browser target did not start');
 socket=new WebSocket(page.webSocketDebuggerUrl);
 await new Promise((resolve,reject)=>{socket.addEventListener('open',resolve,{once:true});socket.addEventListener('error',reject,{once:true});});
 socket.addEventListener('message',event=>{
  const message=JSON.parse(event.data),handler=pending.get(message.id);
  if(handler){pending.delete(message.id);message.error?handler.reject(new Error(JSON.stringify(message.error))):handler.resolve(message.result);}
 });
 const evaluate=async expression=>(await call('Runtime.evaluate',{expression,returnByValue:true})).result.value;
 let result;
 for(let n=0;n<400;n++) {
  result=await evaluate('document.getElementById("u21-result")?.textContent');
  if(result)break;await pause(50);
 }
 await writeFile(`${out}/browser-composition-dom.html`,await evaluate('document.querySelector("[data-u21=flags]")?.outerHTML || document.body.innerText'));
 const screenshot=await call('Page.captureScreenshot',{format:'png'});
 await writeFile(`${out}/browser-composition.png`,Buffer.from(screenshot.data,'base64'));
 if(!result)throw new Error('no browser result in real-clock deadline');
 await writeFile(`${out}/browser-composition-result.json`,JSON.stringify(JSON.parse(result),null,2)+'\n');
 console.log(result);
 await call('Browser.close');
 if(JSON.parse(result).status!=='PASS')process.exitCode=1;
} catch(error) {
 console.error(error.stack);process.exitCode=1;
} finally {
 socket?.close();
}
