#!/usr/bin/env node
/**
 * ATEM PIP Scale-Up Macro
 * Logarithmically scales Camera 3 PIP from 0 to target size
 * over 3 seconds on top of Input 1 (full screen).
 *
 * Usage: node atem-pip-macro.js <ATEM_IP> [--duration 3] [--scale 0.25]
 */

const { Atem } = require('atem-connection');

// --- Configuration ---
const CONFIG = {
  fillSource: 3,        // Camera 3 for PIP
  programSource: 1,     // Input 1 on program
  me: 0,                // M/E bus index
  keyer: 0,             // Upstream keyer index
  fps: 30,
  duration: 3.0,        // seconds
  targetScale: 0.25,    // 25% of full frame (0–1 range, mapped to ATEM units)
  pipX: 7000,           // PIP X position (ATEM units, range roughly -16000 to 16000)
  pipY: -4200,          // PIP Y position
  logSteepness: 5.0,    // Higher = more pronounced log curve
};

// --- Parse CLI args ---
const args = process.argv.slice(2);
const atemIp = args.find(a => !a.startsWith('--'));
if (!atemIp) {
  console.error('Usage: node atem-pip-macro.js <ATEM_IP> [--duration N] [--scale N]');
  process.exit(1);
}
const flagVal = (flag) => {
  const i = args.indexOf(flag);
  return i !== -1 ? parseFloat(args[i + 1]) : undefined;
};
CONFIG.duration = flagVal('--duration') ?? CONFIG.duration;
CONFIG.targetScale = flagVal('--scale') ?? CONFIG.targetScale;

// --- Easing ---
function logEaseOut(t, k = CONFIG.logSteepness) {
  return Math.log(1 + t * k) / Math.log(1 + k);
}

// --- Main ---
async function main() {
  const atem = new Atem();

  console.log(`Connecting to ATEM at ${atemIp}...`);
  atem.on('error', (e) => console.error('ATEM error:', e));

  await atem.connect(atemIp);
  await new Promise((resolve) => atem.on('connected', resolve));
  console.log('Connected.');

  // Set Input 1 on program
  await atem.changeProgramInput(CONFIG.programSource, CONFIG.me);

  // Configure upstream keyer as DVE with Camera 3
  await atem.setUpstreamKeyerType({
    mixEffectKeyType: 1, // 1 = DVE
  }, CONFIG.me, CONFIG.keyer);

  await atem.setUpstreamKeyerFillSource(CONFIG.fillSource, CONFIG.me, CONFIG.keyer);

  // Start at scale 0 so PIP is invisible
  const maxSize = CONFIG.targetScale * 1000; // ATEM DVE size units (1000 = full)
  await atem.setUpstreamKeyerDVESettings({
    sizeX: 0,
    sizeY: 0,
    positionX: CONFIG.pipX,
    positionY: CONFIG.pipY,
    maskEnabled: false,
  }, CONFIG.me, CONFIG.keyer);

  // Key it on-air
  await atem.setUpstreamKeyerOnAir(true, CONFIG.me, CONFIG.keyer);

  // Animate
  const totalFrames = Math.round(CONFIG.duration * CONFIG.fps);
  const frameInterval = 1000 / CONFIG.fps;

  console.log(`Scaling PIP over ${CONFIG.duration}s (${totalFrames} frames)...`);

  const startTime = Date.now();

  for (let frame = 0; frame <= totalFrames; frame++) {
    const t = frame / totalFrames;
    const eased = logEaseOut(t);
    const size = Math.round(maxSize * eased);

    await atem.setUpstreamKeyerDVESettings({
      sizeX: size,
      sizeY: size,
    }, CONFIG.me, CONFIG.keyer);

    // Maintain frame timing
    const nextTime = startTime + (frame + 1) * frameInterval;
    const sleepMs = nextTime - Date.now();
    if (sleepMs > 0) {
      await new Promise((r) => setTimeout(r, sleepMs));
    }
  }

  console.log('Transition complete.');
  await atem.disconnect();
  process.exit(0);
}

main().catch((err) => {
  console.error('Fatal:', err);
  process.exit(1);
});
