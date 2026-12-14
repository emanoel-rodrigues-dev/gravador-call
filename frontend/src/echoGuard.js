const WINDOW = 24;
const MIN_SAMPLES = 8;
const CALL_AUDIBLE = 0.08;
const ECHO_CORRELATION = 0.5;
const ECHO_CORRELATION_SUSTAINED = 0.3;
const HINT_WINDOW = 40;
const HINT_SHARE = 0.5;

function pearson(a, b) {
  const n = a.length;
  const ma = a.reduce((s, v) => s + v, 0) / n;
  const mb = b.reduce((s, v) => s + v, 0) / n;
  let num = 0;
  let da = 0;
  let db = 0;
  for (let i = 0; i < n; i += 1) {
    const x = a[i] - ma;
    const y = b[i] - mb;
    num += x * y;
    da += x * x;
    db += y * y;
  }
  if (da < 1e-4 || db < 1e-4) return null;
  return num / Math.sqrt(da * db);
}

export function createEchoGuard() {
  const mic = [];
  const sys = [];
  const flags = [];
  return function check(micLevel, sysLevel) {
    mic.push(micLevel);
    sys.push(sysLevel);
    if (mic.length > WINDOW) {
      mic.shift();
      sys.shift();
    }
    const wasSustained = flags.length >= HINT_WINDOW && flags.reduce((s, v) => s + v, 0) / HINT_WINDOW >= HINT_SHARE;
    const limit = wasSustained ? ECHO_CORRELATION_SUSTAINED : ECHO_CORRELATION;
    let echo = false;
    if (mic.length >= MIN_SAMPLES && Math.max(...sys) > CALL_AUDIBLE) {
      const r = pearson(mic, sys);
      if (r === null) {
        const gap = mic.reduce((s, v, i) => s + Math.abs(v - sys[i]), 0) / mic.length;
        echo = gap < 0.2;
      } else {
        echo = r >= limit;
      }
    }
    flags.push(echo ? 1 : 0);
    if (flags.length > HINT_WINDOW) flags.shift();
    const sustained = flags.length >= HINT_WINDOW && flags.reduce((s, v) => s + v, 0) / HINT_WINDOW >= HINT_SHARE;
    return { echo, sustained };
  };
}
