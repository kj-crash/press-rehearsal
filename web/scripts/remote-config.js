const remoteConfigStorage='prkey-remote-shortcuts-v1';
let remoteConfig={};
let remoteConfigRevision=null;
let remoteConfigBlocked=false;

function blockRemoteConfig(message, knownUnsaved=false){
  remoteConfigBlocked=true;
  const alert=document.getElementById('remoteConfigError');
  document.getElementById('remoteConfigErrorText').textContent=message+' Changes visible on this page '+(knownUnsaved?'are not':'may not be')+' saved. Record them before reloading.';
  alert.hidden=false;
}

document.getElementById('remoteConfigReload').onclick=()=>{
  if(confirm('Reload the latest settings? Unsaved changes visible on this page will be discarded.')) location.reload();
};

function legacyRemoteConfig(){
  let shortcuts={};
  let checks=[];
  try { shortcuts=JSON.parse(localStorage.getItem(remoteConfigStorage)||'{}'); } catch {}
  try { checks=JSON.parse(localStorage.getItem('prkey-custom-checks-v1')||'[]'); } catch {}
  return {...(shortcuts&&typeof shortcuts==='object'?shortcuts:{}), custom_checks:Array.isArray(checks)?checks:[]};
}

async function writeRemoteConfig(config){
  const saved=await call('/remote-config',{...config,_revision:remoteConfigRevision});
  const {_revision,...next}=saved;
  if(typeof _revision!=='string') throw Error('The server did not return a settings revision.');
  remoteConfigRevision=_revision;
  remoteConfig=next;
  return remoteConfig;
}

let remoteConfigReady=(async()=>{
  const server=await call('/remote-config');
  if(typeof server?.revision!=='string') throw Error('The server did not return a settings revision.');
  remoteConfigRevision=server.revision;
  remoteConfig=server.config;
  if(!server.configured) await writeRemoteConfig({...remoteConfig,...legacyRemoteConfig()});
  return remoteConfig;
})().catch(error=>{blockRemoteConfig('Remote settings could not be loaded: '+error.message); return remoteConfig;});

// Serialize saves from one page, so rapid changes use the revision returned by
// the preceding save. A conflict or uncertain network result requires reload.
let remoteConfigQueue=remoteConfigReady;
function saveRemoteConfig(value){
  const change=structuredClone(value);
  remoteConfigQueue=remoteConfigQueue.then(async()=>{
    if(remoteConfigBlocked){
      show('Remote settings are not being saved. Refresh the page to load the latest settings.',0);
      return;
    }
    try { await writeRemoteConfig({...remoteConfig,...change}); }
    catch(error){
      blockRemoteConfig('Could not confirm remote settings were saved: '+error.message,error.status===409 || error.status===428);
    }
  });
  return remoteConfigQueue;
}
