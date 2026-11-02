// C0's optional existing-browser entry. Use INSTEAD OF the Python dispatch.
// Imports the actual U10 controller and U01 ctx. No microphone or chat send.
// C0 serves this test-owned module on its isolated same-origin candidate.
export async function prepareCanary(ctx, syntheticWav, {requestKey='asr'}={}) {
  if (!(syntheticWav instanceof Blob) || syntheticWav.size>1024*1024 || syntheticWav.size<44)
    throw Error('short synthetic WAV required');
  const {createMaterialsPort,createASRClient,blobBase64}=await import('/web/features/asr/client.js');
  const {createASRController}=await import('/web/features/asr/feature.js');
  const draft=await ctx.dispatch('chat:draft-capture',{});
  if(!draft?.session_id||!draft.draft_id||!Number.isInteger(draft.revision))throw Error('current U01 draft required');
  const materials=createMaterialsPort(ctx.http),client=createASRClient(ctx.http);
  const upload=await materials.upload({session_id:draft.session_id,request_key:'audio',
    original_name:'synthetic-canary.wav',declared_mime:'audio/wav',content_base64:await blobBase64(syntheticWav)});
  const prepared=await client.prepare({session_id:draft.session_id,request_key:requestKey,
    upload_request_key:'audio',draft_id:draft.draft_id,draft_revision:draft.revision,
    material_ref:upload.material_ref,options:{}});
  const controller=createASRController(ctx,{client,pollInterval:0});
  await controller.restore(draft.session_id);
  // Prepare/upload never submit. C0 explicitly calls submitOnce after review.
  let submitted=false;
  return {prepared,
    async submitOnce(){if(submitted)throw Error('one explicit submit only');submitted=true;return controller.submit(requestKey);},
    async resume(){return controller.resume(requestKey);},
    async persistedReadback(){return client.list(draft.session_id);},
    async insertOriginalDraft(){return controller.insert(requestKey);},
    dispose(){controller.dispose();}};
}
