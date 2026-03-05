#!/usr/bin/env node
/**
 * Roland Video Switcher PIP Scale-Up Macro
 * Logarithmically scales Camera 3 PIP from 0 to target size
 * over 3 seconds on top of Input 1 (full screen).
 *
 * Roland switchers are controlled via MIDI CC messages.
 * Tested with V-8HD / V-60HD — adjust CC_MAP for your model.
 *
 * Usage: node roland-pip-macro.js [--port "Roland V-8HD"] [--duration 3] [--channel 0]
 *
 * To list available MIDI ports:  node roland-pip-macro.js --list
 */

const easymidi = require('easymidi');

// --- MIDI CC Map ---
// These CC numbers are model-specific. Consult your Roland switcher's
// MIDI Implementation Chart (usually in the Reference Manual PDF).
//
// Below are representative values for the V-8HD. Other models (V-60HD,
// VR-4HD, VR-6HD, VR-120HD) will differ — update these accordingly.
const CC_MAP = {
  pipSize:     20,  // CC# for PIP/inset window size (0–127)
  pipPosX:     21,  // CC# for PIP horizontal position (0–127)
  pipPosY:     22,  // CC# for PIP vertical position (0–127)
  pipSource:   23,  // CC# for PIP input source selection
  pipOnOff:    24,  // CC# to enable/disable PIP overlay
  pgmSelect:   0,   // CC# (or Program Change) for program bus input select
};

// Source mapping — which MIDI value selects which input
// (model-specific, check your MIDI chart)
const SOURCE_MAP = {
  1: 0,    // Input 1 -> MIDI value 0
  2: 32,   // Input 2 -> MIDI value 32
  3: 64,   // Input 3 -> MIDI value 64
  4: 96,   // Input 4 -> MIDI value 96
};

// --- Configuration ---
const CONFIG = {
  fillSource: 3,        // Camera 3 for PIP
  programSource: 1,     // Input 1 on program
  midiChannel: 0,       // MIDI channel (0-15)
  fps: 30,
  duration: 3.0,        // seconds
  targetSize: 100,      // target PIP size as MIDI CC value (0–127)
  pipPosX: 100,         // PIP X position (0=left, 64=center, 127=right)
  pipPosY: 100,         // PIP Y position (0=top, 64=center, 127=bottom)
  logSteepness: 5.0,    // Higher = more pronounced log curve
  midiPortName: null,   // null = first available Roland port
};

// --- Parse CLI args ---
const args = process.argv.slice(2);

if (args.includes('--list')) {
  console.log('Available MIDI output ports:');
  easymidi.getOutputs().forEach((name, i) => console.log(`  [${i}] ${name}`));
  process.exit(0);
}

const flagVal = (flag) => {
  const i = args.indexOf(flag);
  return i !== -1 ? args[i + 1] : undefined;
};

CONFIG.midiPortName = flagVal('--port') ?? CONFIG.midiPortName;
CONFIG.duration = parseFloat(flagVal('--duration') ?? CONFIG.duration);
CONFIG.midiChannel = parseInt(flagVal('--channel') ?? CONFIG.midiChannel, 10);
CONFIG.targetSize = parseInt(flagVal('--size') ?? CONFIG.targetSize, 10);

// --- Easing ---
function logEaseOut(t, k = CONFIG.logSteepness) {
  return Math.log(1 + t * k) / Math.log(1 + k);
}

// --- Helpers ---
function sendCC(output, cc, value) {
  output.send('cc', {
    controller: cc,
    value: Math.max(0, Math.min(127, Math.round(value))),
    channel: CONFIG.midiChannel,
  });
}

function sleep(ms) {
  return new Promise((r) => setTimeout(r, ms));
}

// --- Find MIDI port ---
function findPort() {
  const outputs = easymidi.getOutputs();

  if (CONFIG.midiPortName) {
    const match = outputs.find(
      (name) => name.toLowerCase().includes(CONFIG.midiPortName.toLowerCase())
    );
    if (!match) {
      console.error(`MIDI port "${CONFIG.midiPortName}" not found.`);
      console.error('Available ports:', outputs.join(', ') || '(none)');
      process.exit(1);
    }
    return match;
  }

  // Auto-detect: look for anything with "roland" or "v-" in the name
  const auto = outputs.find(
    (name) => /roland|v-\d+hd|vr-/i.test(name)
  );
  if (auto) return auto;

  if (outputs.length > 0) {
    console.warn(`No Roland port detected. Using first available: "${outputs[0]}"`);
    return outputs[0];
  }

  console.error('No MIDI output ports found. Is your Roland switcher connected via USB?');
  process.exit(1);
}

// --- Main ---
async function main() {
  const portName = findPort();
  console.log(`Opening MIDI port: ${portName}`);
  const output = new easymidi.Output(portName);

  // Set program bus to Input 1
  console.log(`Setting program to Input ${CONFIG.programSource}`);
  sendCC(output, CC_MAP.pgmSelect, SOURCE_MAP[CONFIG.programSource]);

  // Set PIP source to Camera 3
  console.log(`Setting PIP source to Input ${CONFIG.fillSource}`);
  sendCC(output, CC_MAP.pipSource, SOURCE_MAP[CONFIG.fillSource]);

  // Set PIP position
  sendCC(output, CC_MAP.pipPosX, CONFIG.pipPosX);
  sendCC(output, CC_MAP.pipPosY, CONFIG.pipPosY);

  // Start with PIP size at 0 and enable overlay
  sendCC(output, CC_MAP.pipSize, 0);
  sendCC(output, CC_MAP.pipOnOff, 127); // 127 = ON
  await sleep(50); // Let the switcher process

  // Animate
  const totalFrames = Math.round(CONFIG.duration * CONFIG.fps);
  const frameInterval = 1000 / CONFIG.fps;

  console.log(`Scaling PIP over ${CONFIG.duration}s (${totalFrames} frames)...`);

  const startTime = Date.now();

  for (let frame = 0; frame <= totalFrames; frame++) {
    const t = frame / totalFrames;
    const eased = logEaseOut(t);
    const size = CONFIG.targetSize * eased;

    sendCC(output, CC_MAP.pipSize, size);

    // Maintain frame timing
    const nextTime = startTime + (frame + 1) * frameInterval;
    const sleepMs = nextTime - Date.now();
    if (sleepMs > 0) {
      await sleep(sleepMs);
    }
  }

  console.log('Transition complete.');
  output.close();
  process.exit(0);
}

main().catch((err) => {
  console.error('Fatal:', err);
  process.exit(1);
});
