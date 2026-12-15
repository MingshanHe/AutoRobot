// Drawings that are part of the app: the mark, the icons of the sidebar, and one line drawing per example.
import { raw } from './core.js';

export const LOGO = raw('<svg viewBox="0 0 128 128" role="img" aria-label="AutoRobot"><rect width="128" height="128" rx="29" fill="#1b1b1e"/><g stroke-linecap="round" fill="none"><path d="M64 33 34 97M64 33 94 97" stroke="#fff" stroke-width="17"/><path d="M47 74H81" stroke="#ee1c2e" stroke-width="13"/></g><circle cx="64" cy="33" r="16" fill="#ee1c2e"/><circle cx="64" cy="33" r="6" fill="#fff"/></svg>');

const IC = { search: 'M8 13a5 5 0 1 0 0-10 5 5 0 0 0 0 10zM12 12l4 4', plus: 'M9 3v12M3 9h12', lib: 'M3 3h5v12H3zM8 3h4v12H8zM13 4l3 .6-2 10.4-2.4-.5', har: 'M3 4h4v4H3zM11 4h4v4h-4zM7 12h4v4H7zM7 6h4M5 8v6h2M13 8v6h-2', set: 'M3 5h7M14 5h1M3 13h1M8 13h7M12 5m-2 0a2 2 0 1 0 4 0 2 2 0 1 0-4 0M6 13m-2 0a2 2 0 1 0 4 0 2 2 0 1 0-4 0', cloud: 'M5 14a3.5 3.5 0 0 1 .3-7A4.5 4.5 0 0 1 14 8a3 3 0 0 1 0 6zM9 12V8M7.4 9.6 9 8l1.6 1.6', side: 'M3 3h12v12H3zM7 3v12' };
export const icon = (k) => raw(`<svg class="ic" viewBox="0 0 18 18" aria-hidden="true"><path d="${IC[k]}"/></svg>`);

const DRAW = {
  L1: '<path class="f" d="M30 66h44v7H30zM42 66V44h20v22"/><path class="f" d="m47 36 46-22a7 7 0 0 1 6 13L54 48a7 7 0 0 1-7-12z"/><circle class="k" cx="52" cy="43" r="3"/><path class="gy" d="M100 34a52 52 0 0 1-12 26" stroke-dasharray="3 4"/>',
  L2: '<path class="f" d="M18 68h40v6H18zM30 68V52h16v16"/><path class="f" d="m34 46 12-30a5.500 5.500 0 0 1 11 3L45 52a6 6 0 0 1-11-6z"/><path class="f" d="m50 13 44 12a5 5 0 0 1-3 10L48 23a5 5 0 0 1 2-10z"/><circle class="k" cx="40" cy="49" r="2.500"/><circle class="k" cx="51" cy="18" r="2.500"/><circle class="gy" cx="92" cy="44" r="14" stroke-dasharray="3 4"/>',
  L3: '<path class="f" d="M20 30h28v22H20z"/><path class="f" d="m46 33 24-17 8 4-26 22zM46 49l24 17 8-4-26-22z"/><path class="f" d="m70 16 34 8v7l-30-4zM70 66l34-8v-7l-30 4z"/><circle class="gy" cx="97" cy="41" r="8"/><circle class="k" cx="48" cy="38" r="2"/><circle class="k" cx="48" cy="45" r="2"/>',
  L4: '<path class="f" d="M26 14h34v10H26z"/><path d="M34 24 24 44l26 8M54 24l-4 28 30-4M50 52 62 72M80 48 62 72M24 44l10-20"/><circle class="k" cx="24" cy="44" r="2"/><circle class="k" cx="50" cy="52" r="2"/><circle class="k" cx="80" cy="48" r="2"/><path class="gy" d="M44 72q18-16 40 0z" stroke-dasharray="3 4"/>',
  L5: '<path class="f" d="M30 24h60v16H30z"/><path d="M36 40 28 54l8 16M50 40l-6 14 6 16M70 40l6 14-6 16M84 40l8 14-8 16"/><circle class="k" cx="97" cy="28" r="2"/><path class="f" d="M90 20h14v14H90z"/>',
};
export const drawing = (level) => raw(`<svg class="ln" viewBox="0 0 120 80" aria-hidden="true">${DRAW['L' + level] || DRAW.L1}</svg>`);
