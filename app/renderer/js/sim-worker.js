// MuJoCo in a worker, for moving a robot by hand and seeing the torque. The result of a version always comes from the core, never from here.
import loadMujoco from '../vendor/mujoco/mujoco.js';

let mj, model, data, timer, names, joints, last;

async function load({ xml, meshes, home }) {
  mj ||= await loadMujoco({ locateFile: (f) => new URL('../vendor/mujoco/' + f, import.meta.url).href });
  stop();
  const vfs = new mj.MjVFS();
  for (const [name, buf] of Object.entries(meshes)) vfs.addBuffer(name, new Uint8Array(buf));
  model = mj.MjModel.from_xml_string(xml, vfs);
  vfs.delete();
  data = new mj.MjData(model);
  const O = mj.mjtObj;
  names = [];
  for (let b = 1; b < model.nbody; b++) names.push(mj.mj_id2name(model, O.mjOBJ_BODY.value, b));
  joints = [];
  for (let a = 0; a < model.nu; a++) {
    const id = mj.mj_id2name(model, O.mjOBJ_ACTUATOR.value, a);
    joints.push({ id, act: a, q: model.jnt_qposadr[mj.mj_name2id(model, O.mjOBJ_JOINT.value, id)] });
  }
  for (const [id, deg] of Object.entries(home)) {
    const j = mj.mj_name2id(model, O.mjOBJ_JOINT.value, id);
    if (j >= 0 && deg != null) data.qpos[model.jnt_qposadr[j]] = (deg * Math.PI) / 180;
  }
  for (const j of joints) data.ctrl[j.act] = data.qpos[j.q];
  mj.mj_forward(model, data);
  postMessage({ ready: true, joints: joints.map((j) => j.id), version: mj.mj_versionString?.() });
  last = performance.now();
  timer = setInterval(tick, 16);
}

function tick() {
  const now = performance.now(), dt = model.opt.timestep;
  const n = Math.min(60, Math.round((now - last) / 1000 / dt));       // when it cannot keep up it runs slower instead of skipping
  last = now;
  for (let i = 0; i < n; i++) mj.mj_step(model, data);
  const poses = {}, x = data.xpos, q = data.xquat;
  names.forEach((id, i) => {
    const b = i + 1;
    poses[id] = [x[b * 3] * 1e3, x[b * 3 + 1] * 1e3, x[b * 3 + 2] * 1e3, q[b * 4], q[b * 4 + 1], q[b * 4 + 2], q[b * 4 + 3]];
  });
  const out = {};
  for (const j of joints) out[j.id] = { deg: (data.qpos[j.q] * 180) / Math.PI, tau: data.actuator_force[j.act] };
  if (!Number.isFinite(out[joints[0]?.id]?.deg ?? 0)) { stop(); return postMessage({ error: 'the motion became unstable' }); }
  postMessage({ poses, joints: out });
}

function stop() {
  clearInterval(timer);
  data?.delete();
  model?.delete();
  data = model = null;
}

onmessage = async ({ data: m }) => {
  try {
    if (m.load) await load(m.load);
    else if (m.target && data) data.ctrl[joints.find((j) => j.id === m.target.id).act] = (m.target.deg * Math.PI) / 180;
  } catch (e) {
    stop();
    postMessage({ error: typeof e === 'number' ? mj.getExceptionMessage?.(e)?.join(' ') || String(e) : e.message || String(e) });
  }
};
