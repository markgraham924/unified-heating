// Shelly master controller for water and guarded electric heating.
let TOPIC = "unified_heating/kitchen_guard/v1";
let DEVICES = {master:"020000000004", fan:"020000000005", element:"020000000006"};
let FAN = "192.0.2.35";
let ELEMENT = "192.0.2.196";
let deadline = 0;
let phase = "off";
let bootUntil = 0;
let busy = false;
let fault = false;
let lastStop = "idle";
let coolingUntil = 0;
let fanStartedAt = 0;
let fanLowSamples = 0;
let epoch = 0;
let mode = "water";
let electricStarted = false;
let electricReady = false;
let overrunUntil = 0;
let overrunFault = "";
let stopRequest = null;
let seenRequests = [];
let nextRequest = 0;
let waterMasterUntil = 0;
let waterBootStarted = 0;

function now() { return Shelly.getComponentStatus("sys").unixtime || 0; }
function master() { return Shelly.getComponentStatus("switch",0); }
function safeMaster() {
  let c = Shelly.getComponentConfig("switch",0);
  return c && c.initial_state==="off" && c.auto_off===true &&
    c.auto_off_delay>0 && c.auto_off_delay<=15 && c.in_mode==="detached";
}
function shutdown(latch, reason) {
  deadline=0;
  phase="off";
  epoch++;
  waterMasterUntil=0;
  waterBootStarted=0;
  electricStarted=false;
  electricReady=false;
  overrunUntil=0;
  overrunFault="";
  if (latch) fault=true;
  if (reason) lastStop=reason;
  if (master().output) Shelly.call("Switch.Set",{id:0,on:false});
}
function retry(reason) {
  coolingUntil=now()+15;
  shutdown(false,reason);
}
function read(url, next) {
  Shelly.call("HTTP.GET",{url:url,timeout:1},function(r,e) {
    if (e || !r || r.code!==200) { next(null); return; }
    let data=null;
    try { data=JSON.parse(r.body); } catch (_) {}
    next(data);
  });
}
function device(host, method, next) {
  read("http://"+host+"/rpc/"+method,next);
}
function reply(msg, data) {
  data.v=1; data.op=msg.op; data.id=msg.id; data.devices=DEVICES;
  MQTT.publish(TOPIC+"/response",JSON.stringify(data),0,false);
}
function eligible(boiler) {
  return boiler && boiler.heatingpump==="on" && boiler.tapwateractive==="off" &&
    typeof boiler.curflowtemp==="number" && boiler.curflowtemp<=85 &&
    boiler.curflowtemp >= (phase==="running" ? 22 : 25);
}
function validElement(state) {
  return state && state.output===false && typeof state.apower==="number" &&
    state.apower>=0 && state.apower<=2 && (!state.errors || state.errors.length===0);
}
function masterOffConfirmed() {
  let state=master();
  return state && state.output===false;
}

function finishStop(element) {
  if (!stopRequest || !(masterOffConfirmed() || validElement(element))) return;
  let msg=stopRequest;
  stopRequest=null;
  reply(msg,{ok:true,element_on:false,element_watts:0,remaining_s:0});
}

function electricTick() {
  if (busy) return;
  let supply=master();
  let permitted=now()<deadline && MQTT.isConnected();
  if (!safeMaster() || fault || !supply || typeof supply.apower!=="number" ||
      supply.apower<0 || supply.apower>1250 || (phase!=="off" && !supply.output)) {
    shutdown(true,"electric_master_feedback_invalid");
    finishStop(null);
    return;
  }
  if (!permitted && !electricStarted && !overrunUntil) {
    shutdown(false);
    finishStop(null);
    return;
  }
  busy=true;
  let cycle=epoch;
  function ended() { busy=false; }
  function fail(reason) {
    shutdown(true,reason);
    ended();
    finishStop(null);
  }
  function stillOwn() { return cycle===epoch && !fault; }
  function wantsHeat() { return stillOwn() && now()<deadline && MQTT.isConnected(); }
  function setMaster(next) {
    Shelly.call("Switch.Set",{id:0,on:true,toggle_after:15},function(_,error) {
      if (!stillOwn() || error) { fail("electric_master_command_failed");return; }
      next();
    });
  }
  function setFan(next) {
    device(FAN,"Switch.Set?id=0&on=true&toggle_after=12",function(response) {
      if (!response || !stillOwn()) { fail("electric_fan_command_failed");return; }
      next();
    });
  }
  if (phase==="off") {
    if (supply.output) { fail("unexpected_master_output");return; }
    phase="boot";
    bootUntil=now()+11;
    setMaster(ended);
    return;
  }
  device(ELEMENT,"Switch.GetStatus?id=0",function(element) {
    if (!stillOwn()) { ended();return; }
    if (!element && phase==="boot" && now()<bootUntil) { ended();return; }
    // A thermal trip can cut the element Shelly's supply alone. Keep cooling
    // only when independent upstream power and current fan feedback agree.
    if (!element && (electricStarted || overrunUntil) && master().apower<=65) {
      deadline=0;
      overrunFault="electric_element_feedback_lost";
      if (!overrunUntil) overrunUntil=now()+120;
      device(FAN,"Switch.GetStatus?id=0",function(fan) {
        if (!stillOwn() || !fan || fan.output!==true || typeof fan.apower!=="number" ||
            fan.apower<4 || fan.apower>65 || master().apower<fan.apower-8 ||
            master().apower>fan.apower+8) { fail("electric_cooling_feedback_invalid");return; }
        if (now()>=overrunUntil) { fail(overrunFault);return; }
        setMaster(function(){setFan(ended);});
      });
      return;
    }
    if (!element || (element.output!==true && element.output!==false) ||
        typeof element.apower!=="number" || element.apower<0 || element.apower>1200 ||
        (element.errors && element.errors.length)) { fail("electric_element_feedback_invalid");return; }
    device(FAN,"Switch.GetStatus?id=0",function(fan) {
      if (!stillOwn()) { ended();return; }
      if (!fan && phase==="boot" && now()<bootUntil) { ended();return; }
      if (!fan || typeof fan.apower!=="number" || fan.apower<0 || fan.apower>65 ||
          (fan.errors && fan.errors.length)) { fail("electric_fan_feedback_invalid");return; }
      let fanProved=fan.output===true && fan.apower>=4;
      let fanSampleAt=Shelly.getUptimeMs();
      if (element.output && !electricStarted) { fail("uncommanded_electric_element_output");return; }
      if ((element.output || electricStarted || overrunUntil) && !fanProved) {
        fail("electric_air_mover_feedback_lost");return;
      }
      if (!element.output && !electricStarted && !overrunUntil && master().apower>65) {
        fail("unexpected_electric_power");return;
      }
      if (overrunUntil) {
        if (element.output || (element.apower>2 && now()>overrunUntil-116)) {
          fail("electric_element_did_not_turn_off");return;
        }
        finishStop(element);
        if (now()>=overrunUntil) {
          if (overrunFault) { fail(overrunFault);return; }
          shutdown(false);ended();return;
        }
        setMaster(function(){setFan(ended);});
        return;
      }
      function stopElectric() {
        if (!electricStarted) { shutdown(false);ended();finishStop(null);return; }
        device(ELEMENT,"Switch.Set?id=0&on=false",function(response) {
          if (!stillOwn() || !response) { fail("electric_off_command_failed");return; }
          overrunUntil=now()+120;
          setMaster(function(){setFan(ended);});
        });
      }
      if (!wantsHeat()) { stopElectric();return; }
      read("http://192.0.2.140/api/boiler",function(b) {
        if (!stillOwn()) { ended();return; }
        if (!wantsHeat() || !b || b.selflowtemp!==0 || b.heatingpump!=="off" ||
            b.heatingactive!=="off" || b.burngas!=="off" || b.tapwateractive!=="off") {
          stopElectric();return;
        }
        if (phase==="boot") {
          if (!validElement(element) || fan.output!==false || master().apower>3) {
            fail("electric_standby_invalid");return;
          }
          device(ELEMENT,"Shelly.GetDeviceInfo",function(e) {
            if (!stillOwn() || !e || e.mac!==DEVICES.element) { fail("electric_element_identity_invalid");return; }
            device(FAN,"Shelly.GetDeviceInfo",function(f) {
              if (!stillOwn() || !f || f.mac!==DEVICES.fan) { fail("electric_fan_identity_invalid");return; }
              device(ELEMENT,"Switch.GetConfig?id=0",function(c) {
                if (!stillOwn() || !c || c.initial_state!=="off" || c.in_mode!=="detached" ||
                    c.auto_off!==true || c.auto_off_delay<=0 || c.auto_off_delay>10) {
                  fail("electric_relay_configuration_invalid");return;
                }
                setMaster(function(){setFan(function(){
                  phase="starting";
                  fanStartedAt=now();
                  ended();
                });});
              });
            });
          });
          return;
        }
        if (!fanProved || now()-fanStartedAt<3) {
          if (now()-fanStartedAt>=8) { fail("electric_fan_start_failed");return; }
          ended();return;
        }
        device(FAN,"Input.GetStatus?id=0",function(input) {
          if (!stillOwn()) { ended();return; }
          if (!wantsHeat() || !input || input.state!==true) { stopElectric();return; }
          function grant() {
            if (!wantsHeat()) { stopElectric();return; }
            if (Shelly.getUptimeMs()-fanSampleAt>2200) { fail("electric_fan_feedback_stale");return; }
            device(ELEMENT,"Script.Eval?id=1&code=grant%286%29%3B",function(g) {
              if (!stillOwn()) { ended();return; }
              if (!wantsHeat() || Shelly.getUptimeMs()-fanSampleAt>3000 ||
                  !g || (g.result!==true && g.result!=="true")) {
                stopElectric();return;
              }
              device(ELEMENT,"Switch.Set?id=0&on=true&toggle_after=10",function(response) {
                if (!stillOwn() || !response) { fail("electric_element_command_failed");return; }
                electricStarted=true;
                phase="running";
                if (!wantsHeat()) { stopElectric();return; }
                ended();
              });
            });
          }
          setMaster(function(){setFan(function(){
            if (electricReady) { grant();return; }
            device(ELEMENT,"Script.Eval?id=1&code=resetGuard%28%29%3B",function(r) {
              if (!stillOwn() || !r || (r.result!==true && r.result!=="true")) {
                fail("independent_element_watchdog_not_ready");return;
              }
              electricReady=true;
              grant();
            });
          });});
        });
      });
    });
  });
}
function tick() {
  if (mode==="electric" || overrunUntil) {
    electricTick();
    finishStop(null);
    return;
  }
  if (!now() || now()>=deadline || !MQTT.isConnected() || !safeMaster() || fault) {
    if (phase!=="off" || master().output) shutdown(false);
    return;
  }
  if (busy) return;
  if (phase!=="off" && !master().output) {
    let ms=Shelly.getUptimeMs();
    if (phase==="boot" && waterBootStarted && ms-waterBootStarted<2000) return;
    if (waterMasterUntil && ms>=waterMasterUntil) retry("water_native_lease_expired");
    else shutdown(true,"master_opened");
    return;
  }
  if (master().apower>65) { shutdown(true,"unexpected_master_load"); return; }
  busy=true;
  let cycle=epoch;
  function finish(latch,reason) {
    busy=false;
    if (latch!==null && cycle===epoch) {
      if (latch===false && reason) retry(reason);
      else shutdown(latch,reason);
    }
  }
  function valid() { return cycle===epoch && now() && now()<deadline && !fault; }
  read("http://192.0.2.140/api/boiler",function(b) {
    if (!valid()) { finish(null); return; }
    if (!eligible(b)) { finish(false); return; }
    if (phase==="off") {
      if (master().output) { finish(true,"unexpected_master_output"); return; }
      phase="boot";
      bootUntil=now()+11;
      waterBootStarted=Shelly.getUptimeMs();
      Shelly.call("Switch.Set",{id:0,on:true,toggle_after:15},function(_,e) {
        if (cycle!==epoch && master().output) Shelly.call("Switch.Set",{id:0,on:false});
        if (!e && cycle===epoch) waterMasterUntil=waterBootStarted+15000;
        finish(e ? false : null,"master_command_timeout");
      });
      return;
    }
    device(ELEMENT,"Switch.GetStatus?id=0",function(element) {
      if (!valid()) { finish(null); return; }
      if (!element && phase==="boot" && now()<bootUntil) { finish(null); return; }
      if (!element || typeof element.apower!=="number") { finish(false,"element_readback_missing"); return; }
      if (!validElement(element)) { finish(true,"element_readback_unsafe"); return; }
      device(FAN,"Switch.GetStatus?id=0",function(fan) {
        if (!valid()) { finish(null); return; }
        if (!fan && phase==="boot" && now()<bootUntil) { finish(null); return; }
        if (!fan || typeof fan.apower!=="number") { finish(false,"fan_readback_missing"); return; }
        if ((fan.errors && fan.errors.length) || fan.apower>55 ||
            (phase==="boot" && fan.output!==false) ||
            (phase==="running" && fan.output!==true) ||
            (phase==="starting" && fan.output!==true)) { finish(true,"fan_output_or_load_unsafe"); return; }
        if (phase==="starting" && fan.apower<3) {
          if (now()-fanStartedAt<6) { finish(null); return; }
          finish(false,"fan_power_not_yet_confirmed");return;
        }
        if (phase==="running" && fan.apower<3) {
          fanLowSamples++;
          if (fanLowSamples<2) { finish(null); return; }
          finish(false,"fan_power_feedback_dropped");return;
        }
        fanLowSamples=0;
        function renew() {
          if (!valid() || !master().output) { finish(true); return; }
          let started=Shelly.getUptimeMs();
          Shelly.call("Switch.Set",{id:0,on:true,toggle_after:15},function(_,e) {
            if (!valid() || e) { if (master().output) Shelly.call("Switch.Set",{id:0,on:false}); finish(e ? false : null,"master_command_timeout"); return; }
            waterMasterUntil=started+15000;
            device(FAN,"Switch.Set?id=0&on=true&toggle_after=8",function(result) {
              if (!valid()) { finish(null); return; }
              if (!result) { finish(false,"fan_command_timeout"); return; }
              if (phase==="boot") fanStartedAt=now();
              phase=fan.apower>=3 ? "running" : "starting";
              finish(null);
            });
          });
        }
        if (phase!=="boot") {
          renew();
          return;
        }
        device(ELEMENT,"Shelly.GetDeviceInfo",function(eInfo) {
          if (!valid()) { finish(null); return; }
          if (!eInfo) { finish(false,"element_identity_unavailable"); return; }
          if (eInfo.mac!==DEVICES.element) { finish(true,"element_identity_mismatch"); return; }
          device(ELEMENT,"Switch.GetConfig?id=0",function(c) {
            if (!valid()) { finish(null); return; }
            if (!c) { finish(false,"element_config_unavailable"); return; }
            if (c.initial_state!=="off" || c.in_mode!=="detached" || !c.auto_off ||
                c.auto_off_delay<=0 || c.auto_off_delay>10) { finish(true,"element_config_unsafe"); return; }
            device(FAN,"Shelly.GetDeviceInfo",function(fInfo) {
              if (!valid()) { finish(null); return; }
              if (!fInfo) { finish(false,"fan_identity_unavailable"); return; }
              if (fInfo.mac!==DEVICES.fan) { finish(true,"fan_identity_mismatch"); return; }
              renew();
            });
          });
        });
      });
    });
  });
}

MQTT.subscribe(TOPIC+"/request",function(_,payload) {
  let m=null;
  try {m=JSON.parse(payload);} catch (_) {}
  if (!m || m.v!==1 || typeof m.id!=="string" || !m.devices ||
      m.devices.master!==DEVICES.master || m.devices.fan!==DEVICES.fan ||
      m.devices.element!==DEVICES.element || !now() ||
      typeof m.command_expires_utc!=="number" ||
      m.command_expires_utc<now() || m.command_expires_utc>now()+8) return;
  for (let i in seenRequests) {
    if (seenRequests[i]===m.id) return;
  }
  seenRequests[nextRequest]=m.id;
  nextRequest=(nextRequest+1)%32;
  if (m.op==="health") {
    reply(m,{ok:true,water_available:true,commissioned:true,independent_guard:true,watchdog:true,
             fan_feedback_valid:true,pipe_inputs_valid:true,overrun_available:true,lease_limit_s:60,
             local_lease_enforced:safeMaster(),fault_latched:fault,last_stop:lastStop,phase:phase});
  } else if (m.op==="stop") {
    if (mode==="electric") {
      deadline=0;
      stopRequest=m;
      tick();
      return;
    }
    shutdown(false);
    Timer.set(500,false,function() {
      reply(m,{ok:!master().output,element_on:false,element_watts:0,remaining_s:0});
    });
  } else if (m.op==="request") {
    if ((m.mode!=="water" && m.mode!=="electric") || fault || !safeMaster() ||
        typeof m.lease_s!=="number" || m.lease_s<1 || m.lease_s>60 ||
        typeof m.target_c!=="number" || m.target_c<5 || m.target_c>30) {
      reply(m,{ok:false});return;
    }
    if (m.mode!==mode && phase!=="off") {
      reply(m,{ok:false,reason:"previous_mode_still_stopping"});return;
    }
    mode=m.mode;
    if (now()<coolingUntil) { reply(m,{ok:false,reason:lastStop});return; }
    deadline=now()+m.lease_s;
    reply(m,{ok:true,mode:mode,target_c:m.target_c,remaining_s:m.lease_s,
             local_permit:true,fault_latched:false});
    tick();
  }
});
shutdown(false);
Timer.set(2000,true,tick);
