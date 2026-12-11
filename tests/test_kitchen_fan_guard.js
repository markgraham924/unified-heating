const assert = require("node:assert/strict");
const fs = require("node:fs");
const vm = require("node:vm");
const path = require("node:path");

const src = fs.readFileSync(path.join(__dirname, "../commissioning/kitchen_fan_guard.js"), "utf8");
const ids = {master:"020000000004",fan:"020000000005",element:"020000000006"};
function rig({flow=25,pump="on",dhw="off",startupLag=0,electric=false}={}) {
  let clock=1000, tick, sub, out=false, fan=false, ele=false, replies=[];
  let fanOnAt=0, elementLink=true, requestId=0, fanFeedback=true, grantUntil=0, pipeCold=true;
  let guardPermits=true, electricStarts=0, mqttConnected=true;
  const off={initial_state:"off",auto_off:true,auto_off_delay:10,in_mode:"detached"};
  vm.runInNewContext(src,{
    Shelly:{
      getUptimeMs() { return clock*1000; },
      getComponentStatus(t) { return t==="sys"?{unixtime:clock}:{output:out,apower:out?(ele?1013:fan?13:1):0}; },
      getComponentConfig() { return {...off,auto_off_delay:15}; },
      call(method,params,cb) {
        if(method==="Switch.Set"){out=params.on;if(!out){fan=false;ele=false;}cb?.({},0);return;}
        const url=new URL(params.url);
        let value;
        if(url.pathname==="/api/boiler")value={curflowtemp:flow,heatingpump:pump,tapwateractive:dhw,
          burngas:"off",heatingactive:"off",selflowtemp:pump==="off"?0:32};
        else if(url.hostname.endsWith(".196")){
          if(!elementLink){cb(null,1);return;}
          if(url.pathname.endsWith("Switch.Set")){
            assert(electric,"water mode must never command the element");
            ele=url.searchParams.get("on")==="true";
            if(ele){
              assert(fan && fanFeedback && pipeCold && mqttConnected && grantUntil>clock);
              electricStarts++;
            }
            value={};
          }else if(url.pathname.endsWith("Script.Eval")){
            assert(electric,"water mode must never grant an electric lease");
            if(url.searchParams.get("code")==="grant(6);" && guardPermits)grantUntil=clock+6;
            value={result:guardPermits};
          }else value=url.pathname.endsWith("GetDeviceInfo")?{mac:ids.element}:
            url.pathname.endsWith("GetConfig")?off:{output:ele,apower:ele?1000:0};
        } else if(url.pathname.endsWith("GetDeviceInfo"))value={mac:ids.fan};
        else if(url.pathname.endsWith("Input.GetStatus"))value={state:pipeCold};
        else if(url.pathname.endsWith("Switch.Set")){if(!fan)fanOnAt=clock;fan=true;value={};}
        else value={output:fan,apower:fan && fanFeedback && clock-fanOnAt>=startupLag?11:0};
        cb({code:200,body:JSON.stringify(value)},0);
      }
    },
    Timer:{set(_,repeat,f){if(repeat)tick=f;else f();}},
    MQTT:{isConnected:()=>mqttConnected,subscribe(_,f){sub=f;},publish(_,body){replies.push(JSON.parse(body));}}
  });
  return {
    request(mode="water",lease=10,id="test"+(++requestId)){sub("",JSON.stringify({v:1,op:"request",id,devices:ids,command_expires_utc:clock+4,lease_s:lease,target_c:19,mode}));},
    stop(){sub("",JSON.stringify({v:1,op:"stop",id:"stop"+(++requestId),devices:ids,command_expires_utc:clock+4}));},
    step(n=2){clock+=n;if(electric && clock>=grantUntil)ele=false;tick();},
    setFlow(v){flow=v;},
    setElement(v){ele=v;},
    elementLink(v){elementLink=v;},
    fanFeedback(v){fanFeedback=v;},
    pipeCold(v){pipeCold=v;},
    pump(v){pump=v;},
    guardPermits(v){guardPermits=v;},
    mqtt(v){mqttConnected=v;},
    openMaster(){out=false;fan=false;ele=false;},
    get health(){
      sub("",JSON.stringify({v:1,op:"health",id:"health"+(++requestId),devices:ids,command_expires_utc:clock+4}));
      return replies[replies.length-1];
    },
    get state(){return [out,fan];},
    get element(){return ele;},
    get electricStarts(){return electricStarts;},
    get lastReply(){return replies[replies.length-1];}
  };
}
const r=rig();
r.request();r.step();r.step();
assert.deepEqual(r.state,[true,true]);
r.setFlow(22);r.step();
assert.deepEqual(r.state,[true,true]);
r.setFlow(21.9);r.step();
assert.deepEqual(r.state,[false,false]);
const expiry=rig();expiry.request();expiry.step();expiry.step();expiry.step(7);
assert.deepEqual(expiry.state,[false,false]);
const element=rig();element.request();element.step();element.step();element.setElement(true);element.step();
assert.deepEqual(element.state,[false,false]);
assert.equal(element.health.fault_latched,true);
const slow=rig({startupLag:5});
slow.request();slow.step();slow.step();slow.step();
assert.deepEqual(slow.state,[true,true]);
assert.equal(slow.health.fault_latched,false);
const missing=rig();missing.request();missing.step();missing.step();
missing.elementLink(false);missing.step();
assert.deepEqual(missing.state,[false,false]);
assert.equal(missing.health.fault_latched,false);
missing.elementLink(true);missing.step(16);missing.request();missing.step();missing.step();
assert.deepEqual(missing.state,[true,true]);
for(const option of [{flow:24.9},{pump:"off"},{dhw:"on"}]){
  const blocked=rig(option);blocked.request();blocked.step();
  assert.deepEqual(blocked.state,[false,false]);
}
console.log("Fan-only start, overrun, low flow, expired command, active element, pump and hot-water scenarios passed");
const openedEarly=rig();
openedEarly.request("water",50);
openedEarly.step(2);
openedEarly.openMaster();
openedEarly.step(3);
assert.equal(openedEarly.health.fault_latched,true);
const nativeExpired=rig();
nativeExpired.request("water",50);
nativeExpired.step(2);
nativeExpired.openMaster();
nativeExpired.step(16);
assert.equal(nativeExpired.health.fault_latched,false);
assert.equal(nativeExpired.health.last_stop,"water_native_lease_expired");

function electricReady() {
  const x=rig({pump:"off",electric:true});
  x.request("electric",50);
  x.step();
  assert.equal(x.element,false);
  x.step();
  assert.equal(x.element,false);
  x.step();
  assert.equal(x.element,true);
  return x;
}
const heated=electricReady();
heated.stop();
assert.equal(heated.element,false);
assert.deepEqual(heated.state,[true,true]);
heated.step();
assert.equal(heated.lastReply.element_on,false);
heated.step(120);
assert.deepEqual(heated.state,[false,false]);
const fanFailed=electricReady();
fanFailed.fanFeedback(false);
fanFailed.step();
assert.deepEqual(fanFailed.state,[false,false]);
assert.equal(fanFailed.health.fault_latched,true);
const meterFailed=electricReady();
meterFailed.elementLink(false);
meterFailed.step();
assert.deepEqual(meterFailed.state,[false,false]);
const cutoff=electricReady();
cutoff.setElement(false);
cutoff.elementLink(false);
cutoff.step();
assert.deepEqual(cutoff.state,[true,true]);
assert.equal(cutoff.element,false);
cutoff.step(120);
assert.deepEqual(cutoff.state,[false,false]);
assert.equal(cutoff.health.fault_latched,true);
for(const [kind,change] of [
  ["boiler",x=>x.pump("on")],["broker",x=>x.mqtt(false)],["pipes",x=>x.pipeCold(false)],
  ["watchdog",x=>x.guardPermits(false)]
]){
  const x=electricReady();
  change(x);
  x.step();
  assert.equal(x.element,false,kind);
}
const replay=rig({pump:"off",electric:true});
replay.request("electric",10,"repeated");
replay.step();replay.step();replay.step();
replay.request("electric",50,"repeated");
replay.step(5);
assert.equal(replay.element,false);
console.log("Electric start, timed lease, replay, stop, fan failure, watchdog, boiler and MQTT scenarios passed");
