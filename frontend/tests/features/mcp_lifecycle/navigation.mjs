// A ready object from the outgoing document is never readiness for a reload.
export async function reloadDocument({call,ev,wait,trigger}) {
 const origin=await ev('performance.timeOrigin');
 if(trigger)await trigger();else await call('Page.reload');
 await wait(`performance.timeOrigin!==${JSON.stringify(origin)}`);
 await wait('window.ui26?.ready');
}
