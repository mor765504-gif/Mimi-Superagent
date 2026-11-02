import assert from 'node:assert/strict';
import { mkdtemp, writeFile, rm } from 'node:fs/promises';
import { fileURLToPath } from 'node:url';
export const baseUrl = 'https://moodle.example.test';
export const secret = 'SYNTHETIC_COOKIE_DO_NOT_LOG';
export const sesskey = 'SYNTHETIC_SESSKEY_DO_NOT_LOG';
export const cookie = (overrides = {}) => ({name:'MoodleSession',value:secret,domain:'moodle.example.test',hostOnly:true,path:'/',secure:true,httpOnly:true,expires:-1,...overrides});
export const state = (overrides = {}) => ({version:1,origin:baseUrl,userid:42,sesskey,cookies:[cookie()],...overrides});
export async function privateFixture(t, overrides = {}) {
  const dir = await mkdtemp(fileURLToPath(new URL('./private-test-',import.meta.url)));
  t.after(() => rm(dir,{recursive:true,force:true}));
  const ref = `${dir}/auth.json`;
  await writeFile(ref,JSON.stringify(state(overrides)),{mode:0o600});
  return {dir,ref};
}
export async function implementation(name, symbol) {
  const module = await import(`../../../${name}.mjs`).catch(error => {
    if (error.code !== 'ERR_MODULE_NOT_FOUND' || !error.message.includes(`${name}.mjs`)) throw error;
    return {};
  });
  assert.equal(typeof module[symbol],'function',`G1 ${symbol} is implemented`);
  return module[symbol];
}
export const json = (body, status = 200, headers = {}) => new Response(JSON.stringify(body),{status,headers:{'content-type':'application/json',...headers}});
export const html = body => new Response(body,{headers:{'content-type':'text/html'}});
export const identityHTML = '<html><body data-userid="42"><script>M.cfg = {"userid":42,"sesskey":"SYNTHETIC_SESSKEY_DO_NOT_LOG"};</script><h1>Dashboard</h1></body></html>';
export const loginHTML = '<html><body id="page-login-index"><form action="/login/index.php"><input name="username"><input type="password" name="password"></form></body></html>';
export function sequence(responses, seen = []) {
  return async (url, options) => {
    seen.push({url:String(url),...options});
    assert.equal(options.redirect,'manual');
    const response = responses.shift();
    assert.ok(response,'unexpected HTTP request');
    if (response instanceof Error) throw response;
    return typeof response === 'function' ? response(url,options) : response;
  };
}
