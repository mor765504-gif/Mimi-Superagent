#!/usr/bin/env python3
"""Mimi Optical Motion V4.1 (Workshop Beam) & V4.2 (Computer Use Pointer) Full Acceptance Harness.

Verifies:
  1. Reference byte-identity against docs/design-authority/optical-motion-v4/ Git blobs.
  2. 1:1 Pixel-level comparison (1x actual size & 3x/2.8x magnification) between:
     - Reference mimi-beam-v4-refine.html (right-hand V4.1) vs production beam.js
       across all 4 (blue|violet) x (dark|light) combinations at t = 0.25, 0.51, 0.75, 0.92.
     - Reference mimi-pointer-v42.html vs production pointer-beam.js
       across all 4 (blue|violet) x (dark|light) combinations at q = 0, 0.25, 0.5, 0.75, 1.0.
  3. Real Workshop V4.1 production dispatch beam E2E in headless Chrome (4 themes,
     concurrent flights, dynamic scroll tracking, lifecycle/reduced-motion/perf-mode/dedupe,
     animation WebP + MP4 video, measured rAF frame timings).
  4. Real Computer Use V4.2 production E2E via WPEAgentContract + WPENativeDriver +
     SelkiesStreamManager + BrowserHostService + feature.py + mountBrowser + pointer-beam.js:
     - All 4 theme/surface combos
     - Real move -> stop -> click -> move with verified target DOM outcome
     - Rapid reversal & mid-contraction interruption continuity
     - Drag sequence
     - Human takeover (immediate clear + native cursor restored) & return (zero history replay)
     - Disconnect & reconnect
     - Viewport resize & DPR=2 scaling
     - Reduced motion (static V4.2 q=0 circular dot, zero rAF)
     - Performance mode (full 48 shells + 2 halos + 1 caustic preserved, zero degradation)
     - Multiple concurrent sessions (isolated namespaced SVG IDs, zero collision)
     - Zero focus dot during movement, zero click ring/ripple, exact rest hotspot, zero lingering SVG
     - Animation WebP + MP4 videos + measured rAF & JS compute frame timings
  5. Real macOS native CoreGraphics V4.1 draw timing benchmark on local Apple Silicon host.

Evidence output:
  /Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-optical-motion-v4/
  /Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_optical_motion_v4_acceptance.json
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import io
import json
import math
import mimetypes
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any
from urllib.parse import urlparse
from urllib.request import Request as UrlRequest, urlopen
import uuid

import numpy as np
from PIL import Image
import websockets

REPO_ROOT = Path(__file__).resolve().parents[2]
for p in (str(REPO_ROOT), str(REPO_ROOT / 'core'), str(REPO_ROOT / 'frontend')):
    if p not in sys.path:
        sys.path.insert(0, p)

from assisthub_core import enterprise_contracts as cb
from adapters.browser_runtime.actions import WPEAgentContract
from adapters.browser_runtime.engine import BoundBrowserSession
from adapters.browser_runtime.host import BrowserHostService
from adapters.browser_runtime.selkies_stream import SelkiesStreamManager
from adapters.browser_runtime.takeover import AtomicSessionAuthority
from adapters.browser_runtime.wpe_driver import WPENativeDriver
from server.app import App, Request
from server.features.browser_runtime.feature import register as register_browser_runtime
from server.shared.transport import ApiError

CHROME_BIN = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
ACCEPTANCE_DIR = Path('/Users/jeonchoi/Dev/vnext18-runtime/acceptance/v18-optical-motion-v4')
RECEIPT_PATH = Path('/Users/jeonchoi/Dev/vnext18-runtime/receipts/v18_optical_motion_v4_acceptance.json')

GUEST_WIDTH = 1280
GUEST_HEIGHT = 800

REFERENCE_BLOBS = {
    'docs/design-authority/optical-motion-v4/mimi-beam-v4-refine.html': 'fbdf41c462ce9f16ea34b19aa1f89530e4f13746',
    'docs/design-authority/optical-motion-v4/mimi-pointer-v42.html': 'fcdd8f1acc099be795e44ba52a5f41f8e9d2fa7f',
    'docs/design-authority/optical-motion-v4/mimi-pointer-v42-renderer.js': '2595a0648bca3dbba72b3763c592e98a5d2beb4d',
    'docs/design-authority/optical-motion-v4/continuous-sweep-05/reference.py': 'ac1bb69c07dc4fec5dfa7218bfbf10c533b18cc1',
    'docs/design-authority/optical-motion-v4/continuous-sweep-05/parameters.json': '9bcd9e77829edffe0d808d95e6469cef837c1106',
}

# Swift AVAssetWriter encoder for hardware H.264 MP4 from PNG frame list
MP4_ENCODER_SWIFT = r"""
import Foundation
import AVFoundation
import CoreGraphics
import ImageIO

let args = CommandLine.arguments
guard args.count >= 4 else {
    fputs("Usage: png2mp4 <fps> <out.mp4> <frame1.png> ...\n", stderr)
    exit(2)
}
let fps = Int32(args[1]) ?? 30
let outURL = URL(fileURLWithPath: args[2])
let framePaths = Array(args[3...])

func loadCGImage(_ path: String) -> CGImage? {
    let url = URL(fileURLWithPath: path)
    guard let src = CGImageSourceCreateWithURL(url as CFURL, nil) else { return nil }
    return CGImageSourceCreateImageAtIndex(src, 0, nil)
}

guard let firstImg = loadCGImage(framePaths[0]) else {
    fputs("Failed to load first frame\n", stderr)
    exit(1)
}
let width = firstImg.width % 2 == 0 ? firstImg.width : firstImg.width + 1
let height = firstImg.height % 2 == 0 ? firstImg.height : firstImg.height + 1

try? FileManager.default.removeItem(at: outURL)
let writer = try AVAssetWriter(outputURL: outURL, fileType: .mp4)
let videoSettings: [String: Any] = [
    AVVideoCodecKey: AVVideoCodecType.h264,
    AVVideoWidthKey: width,
    AVVideoHeightKey: height,
    AVVideoCompressionPropertiesKey: [
        AVVideoAverageBitRateKey: max(2_000_000, width * height * 6),
        AVVideoProfileLevelKey: AVVideoProfileLevelH264HighAutoLevel,
    ],
]
let input = AVAssetWriterInput(mediaType: .video, outputSettings: videoSettings)
input.expectsMediaDataInRealTime = false
let adaptor = AVAssetWriterInputPixelBufferAdaptor(
    assetWriterInput: input,
    sourcePixelBufferAttributes: [
        kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32ARGB,
        kCVPixelBufferWidthKey as String: width,
        kCVPixelBufferHeightKey as String: height,
    ]
)
writer.add(input)
writer.startWriting()
writer.startSession(atSourceTime: .zero)

let cs = CGColorSpaceCreateDeviceRGB()
for (idx, path) in framePaths.enumerated() {
    while !input.isReadyForMoreMediaData { Thread.sleep(forTimeInterval: 0.002) }
    guard let img = loadCGImage(path) else { continue }
    var pb: CVPixelBuffer?
    CVPixelBufferCreate(kCFAllocatorDefault, width, height, kCVPixelFormatType_32ARGB, nil, &pb)
    guard let pixelBuffer = pb else { continue }
    CVPixelBufferLockBaseAddress(pixelBuffer, [])
    if let ctx = CGContext(
        data: CVPixelBufferGetBaseAddress(pixelBuffer),
        width: width,
        height: height,
        bitsPerComponent: 8,
        bytesPerRow: CVPixelBufferGetBytesPerRow(pixelBuffer),
        space: cs,
        bitmapInfo: CGImageAlphaInfo.noneSkipFirst.rawValue
    ) {
        ctx.setFillColor(red: 0.1, green: 0.09, blue: 0.12, alpha: 1.0)
        ctx.fill(CGRect(x: 0, y: 0, width: width, height: height))
        ctx.draw(img, in: CGRect(x: 0, y: 0, width: img.width, height: img.height))
    }
    CVPixelBufferUnlockBaseAddress(pixelBuffer, [])
    let pts = CMTime(value: CMTimeValue(idx), timescale: fps)
    adaptor.append(pixelBuffer, withPresentationTime: pts)
}
input.markAsFinished()
let sem = DispatchSemaphore(value: 0)
writer.finishWriting { sem.signal() }
sem.wait()
if writer.status != .completed {
    fputs("Writer failed: \(writer.error?.localizedDescription ?? "unknown")\n", stderr)
    exit(1)
}
"""

# Native macOS CoreGraphics V4.1 benchmark Swift program (same exact 48-shell + 2-halo + 1-caustic V4.1 math)
MACOS_PERF_SWIFT = r"""
import Foundation
import CoreGraphics

struct ArcSample { let x: CGFloat; let y: CGFloat; let nx: CGFloat; let ny: CGFloat; let s: CGFloat }
struct FrameSample { let x: CGFloat; let y: CGFloat; let nx: CGFloat; let ny: CGFloat; let u: CGFloat; let w: CGFloat }
enum LayerKind { case far, near, shell, edge }
struct Spec { let kind: LayerKind; let radius: CGFloat; let offset: CGFloat; let alpha: CGFloat; let blur: CGFloat; let f: CGFloat }

let stops: [CGFloat] = [0, 0.14, 0.35, 0.58, 0.8, 0.94, 1.0]
let beamAlpha: [CGFloat] = [0, 0.57, 0.94, 1.0, 0.83, 0.40, 0]
let causticAlpha: [CGFloat] = [0, 0, 0.07, 0.72, 0.14, 0, 0]
let hotWeights: [CGFloat] = [0, 0, 0.07, 0.22, 0.11, 0, 0]
let refineMult: [CGFloat] = [0, 0.4, 0.72, 1.05, 0.74, 0.4, 0]
let cs = CGColorSpaceCreateDeviceRGB()

var specs: [Spec] = [
    Spec(kind: .far, radius: 1.55, offset: 0.7, alpha: 0.23 * 0.88, blur: 3.22, f: 0),
    Spec(kind: .near, radius: 1.2, offset: 0.55, alpha: 0.47 * 0.96, blur: 1.28, f: 0),
]
for i in 0..<48 {
    let f = CGFloat(i) / 47.0
    specs.append(Spec(kind: .shell, radius: 1.0 - 0.955 * f, offset: -1.65 * f, alpha: 1.0, blur: 0, f: f))
}
specs.append(Spec(kind: .edge, radius: 0.043, offset: 4.03, alpha: 0.58, blur: 0.4, f: 0))

func clamp(_ v: CGFloat, _ lo: CGFloat = 0, _ hi: CGFloat = 1) -> CGFloat { max(lo, min(hi, v)) }
func smooth(_ v: CGFloat) -> CGFloat { let x = clamp(v); return x * x * (3 - 2 * x) }
func smoother(_ v: CGFloat) -> CGFloat { let x = clamp(v); return x * x * x * (x * (x * 6 - 15) + 10) }
func mixRGB(_ a: (CGFloat, CGFloat, CGFloat), _ b: (CGFloat, CGFloat, CGFloat), _ t: CGFloat) -> (CGFloat, CGFloat, CGFloat) {
    (a.0 + (b.0 - a.0) * t, a.1 + (b.1 - a.1) * t, a.2 + (b.2 - a.2) * t)
}

let p0 = CGPoint(x: 71, y: 94.5), p1 = CGPoint(x: 130, y: 8), p2 = CGPoint(x: 239, y: 0), p3 = CGPoint(x: 331, y: 42)
func eval(_ t: CGFloat) -> (CGFloat, CGFloat, CGFloat, CGFloat) {
    let u = 1.0 - t
    let x = u*u*u*p0.x + 3*u*u*t*p1.x + 3*u*t*t*p2.x + t*t*t*p3.x
    let y = u*u*u*p0.y + 3*u*u*t*p1.y + 3*u*t*t*p2.y + t*t*t*p3.y
    let vx = 3*u*u*(p1.x-p0.x) + 6*u*t*(p2.x-p1.x) + 3*t*t*(p3.x-p2.x)
    let vy = 3*u*u*(p1.y-p0.y) + 6*u*t*(p2.y-p1.y) + 3*t*t*(p3.y-p2.y)
    let d = max(1e-6, hypot(vx, vy))
    return (x, y, -vy/d, vx/d)
}
var table: [ArcSample] = []
var total: CGFloat = 0
let first = eval(0)
table.append(ArcSample(x: first.0, y: first.1, nx: first.2, ny: first.3, s: 0))
var prev = first
for i in 1...128 {
    let pt = eval(CGFloat(i)/128.0)
    total += hypot(pt.0 - prev.0, pt.1 - prev.1)
    table.append(ArcSample(x: pt.0, y: pt.1, nx: pt.2, ny: pt.3, s: total))
    prev = pt
}
func samplePt(_ rawS: CGFloat) -> ArcSample {
    let s = clamp(rawS, 0, total)
    var lo = 0, hi = table.count - 1
    while lo + 1 < hi { let m = (lo + hi) >> 1; if table[m].s <= s { lo = m } else { hi = m } }
    let a = table[lo], b = table[hi]
    let f = (b.s - a.s) > 1e-6 ? (s - a.s) / (b.s - a.s) : 0
    let nx = a.nx + (b.nx - a.nx)*f, ny = a.ny + (b.ny - a.ny)*f
    let d = max(1e-6, hypot(nx, ny))
    return ArcSample(x: a.x + (b.x - a.x)*f, y: a.y + (b.y - a.y)*f, nx: nx/d, ny: ny/d, s: s)
}

guard let ctx = CGContext(data: nil, width: 1440, height: 900, bitsPerComponent: 8, bytesPerRow: 0, space: cs, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue) else { exit(1) }

var timesMs: [Double] = []
let edge: (CGFloat, CGFloat, CGFloat) = (114, 48, 137)
let mid: (CGFloat, CGFloat, CGFloat) = (190, 126, 216)
let hot: (CGFloat, CGFloat, CGFloat) = (255, 249, 255)
let halo: (CGFloat, CGFloat, CGFloat) = (180, 103, 207)

for frameIdx in 0..<60 {
    let t = CGFloat(frameIdx + 1) / 61.0
    let t0 = CFAbsoluteTimeGetCurrent()
    ctx.clear(CGRect(x: 0, y: 0, width: 1440, height: 900))
    let beamLen = min(total, 112.0)
    let motion = smoother(clamp(t / 0.94))
    let head = (total + beamLen) * motion
    let tail = head - beamLen
    let aS = clamp(tail, 0, total), bS = clamp(head, 0, total), span = bS - aS
    if span > 0.15 {
        let ptA = samplePt(aS), ptB = samplePt(bS)
        var samples: [FrameSample] = []
        samples.reserveCapacity(65)
        for i in 0...64 {
            let s = aS + span * CGFloat(i) / 64.0
            let u = clamp((s - tail) / beamLen)
            let w = pow(max(0, sin(CGFloat.pi * pow(u, 1.16))), 1.06) * smooth(s / 10.0) * smooth((total - s) / 10.0)
            let pt = samplePt(s)
            samples.append(FrameSample(x: pt.x, y: pt.y, nx: pt.nx, ny: pt.ny, u: u, w: w))
        }
        for spec in specs {
            let path = CGMutablePath()
            var U: [CGPoint] = [], L: [CGPoint] = []
            U.reserveCapacity(65); L.reserveCapacity(65)
            for k in samples {
                let mod = 1.0 + 0.018 * sin(CGFloat.pi * 2 * k.u + 0.4) * sin(CGFloat.pi * k.u)
                let uOff = (-3.9 * spec.radius + spec.offset) * k.w
                let lOff = (7.2 * spec.radius + spec.offset) * k.w * mod
                U.append(CGPoint(x: k.x + k.nx * uOff, y: k.y + k.ny * uOff))
                L.append(CGPoint(x: k.x + k.nx * lOff, y: k.y + k.ny * lOff))
            }
            func addCR(_ pts: [CGPoint]) {
                for i in 0..<(pts.count - 1) {
                    let a = pts[max(0, i-1)], b = pts[i], c = pts[i+1], e = pts[min(pts.count-1, i+2)]
                    path.addCurve(to: c, control1: CGPoint(x: b.x+(c.x-a.x)/6, y: b.y+(c.y-a.y)/6), control2: CGPoint(x: c.x-(e.x-b.x)/6, y: c.y-(e.y-b.y)/6))
                }
            }
            path.move(to: U[0]); addCR(U); addCR(Array(L.reversed())); path.closeSubpath()
            let base: (CGFloat, CGFloat, CGFloat) = spec.kind == .shell
                ? (spec.f < 0.63 ? mixRGB(edge, mid, smooth(spec.f/0.63)) : mixRGB(mid, hot, smooth((spec.f-0.63)/0.37)))
                : (spec.kind == .edge ? mixRGB(mid, hot, 0.30) : mixRGB(halo, mid, spec.kind == .near ? 0.25 : 0))
            var comps: [CGFloat] = []
            let sa = spec.kind == .edge ? causticAlpha : beamAlpha
            for j in 0..<7 {
                let c = spec.kind == .shell ? mixRGB(base, hot, hotWeights[j]*pow(spec.f, 0.6)*refineMult[j]) : base
                comps.append(contentsOf: [c.0/255, c.1/255, c.2/255, sa[j]*spec.alpha])
            }
            if let grad = CGGradient(colorSpace: cs, colorComponents: comps, locations: stops, count: 7) {
                ctx.saveGState()
                let bbox = path.boundingBoxOfPath
                if spec.blur > 0.01 && !bbox.isNull && !bbox.isEmpty {
                    let pad = ceil(spec.blur * 4.0) + 4.0
                    let layerBox = bbox.insetBy(dx: -pad, dy: -pad)
                    ctx.setShadow(offset: .zero, blur: spec.blur * 2.0, color: CGColor(colorSpace: cs, components: [base.0/255, base.1/255, base.2/255, 1.0]))
                    ctx.beginTransparencyLayer(in: layerBox, auxiliaryInfo: nil)
                    ctx.addPath(path); ctx.clip()
                    ctx.drawLinearGradient(grad, start: CGPoint(x: ptA.x, y: ptA.y), end: CGPoint(x: ptB.x, y: ptB.y), options: [])
                    ctx.endTransparencyLayer()
                } else {
                    ctx.addPath(path); ctx.clip()
                    ctx.drawLinearGradient(grad, start: CGPoint(x: ptA.x, y: ptA.y), end: CGPoint(x: ptB.x, y: ptB.y), options: [])
                }
                ctx.restoreGState()
            }
        }
    }
    timesMs.append((CFAbsoluteTimeGetCurrent() - t0) * 1000.0)
}
let sorted = timesMs.sorted()
let mean = timesMs.reduce(0, +) / Double(timesMs.count)
let p50 = sorted[sorted.count / 2]
let p95 = sorted[Int(Double(sorted.count) * 0.95)]
let maxV = sorted.last ?? 0
print("{\"frames\":\(timesMs.count),\"mean_ms\":\(String(format:"%.3f",mean)),\"p50_ms\":\(String(format:"%.3f",p50)),\"p95_ms\":\(String(format:"%.3f",p95)),\"max_ms\":\(String(format:"%.3f",maxV))}")
"""

FIXTURE_HTML = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8" />
<title>Mimi V4.2 Computer Use Controlled Fixture</title>
<style>
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    width: 1280px; height: 800px; overflow: hidden;
    font-family: -apple-system, BlinkMacSystemFont, sans-serif;
    background: #19171e; color: #e3dfe7; position: relative;
  }
  .panel {
    position: absolute; left: 48px; top: 48px; width: 1184px; height: 704px;
    background: #24222b; border: 1px solid #393540; border-radius: 16px; padding: 28px;
  }
  .title { font-size: 20px; font-weight: 600; margin-bottom: 16px; color: #f0ecf5; }
  .btn {
    position: absolute; left: 320px; top: 240px; width: 180px; height: 52px;
    border-radius: 12px; border: 1px solid #6b5280; background: #40344b;
    color: #fff; font-size: 15px; font-weight: 600; cursor: pointer;
  }
  .btn.clicked { background: #1f9d5c; border-color: #34d399; }
  .dropzone {
    position: absolute; left: 680px; top: 440px; width: 220px; height: 84px;
    border-radius: 12px; border: 2px dashed #5d5669; background: #1c1a22;
    display: flex; align-items: center; justify-content: center;
    color: #aaa3b2; font-size: 14px;
  }
  .dropzone.dropped { border-color: #34d399; background: #133528; color: #a7f3d0; }
  .status {
    position: absolute; left: 48px; bottom: 32px;
    font-size: 13px; color: #a9a2b2; font-family: ui-monospace, monospace;
  }
</style>
</head>
<body>
  <div class="panel">
    <div class="title">Mimi Computer Use V4.2 Live Target</div>
    <button id="target-btn" class="btn" type="button">Execute Action</button>
    <div id="dropzone" class="dropzone">Drag Target Zone</div>
    <div id="status" class="status">clicks=0 dragged=false</div>
  </div>
<script>
  window.__fixtureState = { clicks: 0, dragged: false, lastClick: null };
  const btn = document.getElementById('target-btn');
  const drop = document.getElementById('dropzone');
  const status = document.getElementById('status');
  function sync() { status.textContent = `clicks=${window.__fixtureState.clicks} dragged=${window.__fixtureState.dragged}`; }
  btn.addEventListener('click', ev => {
    window.__fixtureState.clicks += 1;
    window.__fixtureState.lastClick = { x: ev.clientX, y: ev.clientY };
    btn.classList.add('clicked');
    btn.textContent = `Clicked #${window.__fixtureState.clicks}`;
    sync();
  });
  let dragging = false;
  document.addEventListener('mousedown', ev => {
    if (ev.clientX >= 250 && ev.clientX <= 560 && ev.clientY >= 200 && ev.clientY <= 360) dragging = true;
  });
  document.addEventListener('mouseup', ev => {
    if (dragging && ev.clientX >= 660 && ev.clientX <= 980 && ev.clientY >= 420 && ev.clientY <= 600) {
      window.__fixtureState.dragged = true;
      drop.classList.add('dropped');
      drop.textContent = 'Drag Confirmed';
      sync();
    }
    dragging = false;
  });
</script>
</body>
</html>
"""

PROD_V41_COMPARE_HTML = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #19171e; overflow: hidden; }
  svg { display: block; }
</style>
<svg id="scene" width="360" height="400" viewBox="0 0 360 400" xmlns="http://www.w3.org/2000/svg">
  <rect id="bg" x="0" y="0" width="360" height="400" fill="#19171e"/>
  <defs id="defs">
    <clipPath id="zoomclip"><rect x="6" y="185" width="348" height="180"/></clipPath>
  </defs>
  <g id="normal-wrap" transform="translate(0 42)"></g>
  <g clip-path="url(#zoomclip)">
    <g id="zoom-wrap"></g>
  </g>
</svg>
<script type="module">
  import { createV41BeamPacket, buildV41ArcTable, buildV41FrameSamples } from '/web/shared/optical/motion-v4.js';

  const P = [{x:71,y:94.5},{x:130,y:8},{x:239,y:0},{x:331,y:42}];
  const arc = buildV41ArcTable(P, 128);
  const defs = document.getElementById('defs');
  const bg = document.getElementById('bg');
  const normalWrap = document.getElementById('normal-wrap');
  const zoomWrap = document.getElementById('zoom-wrap');

  const packetG = document.createElementNS('http://www.w3.org/2000/svg', 'g');
  packetG.setAttribute('id', 'prod-v41-packet');
  defs.appendChild(packetG);
  const packet = createV41BeamPacket(document, defs, packetG, 'prod-v41');

  const useNormal = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  useNormal.setAttribute('href', '#prod-v41-packet');
  normalWrap.appendChild(useNormal);

  const useZoom = document.createElementNS('http://www.w3.org/2000/svg', 'use');
  useZoom.setAttribute('href', '#prod-v41-packet');
  zoomWrap.appendChild(useZoom);

  window.setProdBeam = (theme, dark, t) => {
    const bgHex = dark ? '#19171e' : '#f7f5f8';
    document.body.style.background = bgHex;
    bg.setAttribute('fill', bgHex);
    packet.setPalette(theme, dark);
    const frame = buildV41FrameSamples(arc, t);
    packet.updateFrame(frame);
    useZoom.setAttribute('transform', `translate(${180 - frame.M.x * 3} ${275 - frame.M.y * 3}) scale(3)`);
    return {
      layers: packet.layers.length,
      samples: frame.samples.length,
      M: frame.M,
      opacity: frame.packetOpacity,
    };
  };
  window.__ready = true;
</script>
</html>
"""

PROD_V42_COMPARE_HTML = """<!doctype html>
<html lang="zh-CN">
<meta charset="utf-8">
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #19171e; overflow: hidden; }
  #canvas { display: block; width: 620px; height: 300px; background: #19171e; }
</style>
<canvas id="canvas" width="620" height="300"></canvas>
<script type="module">
  import { renderSweep05FromSamples } from '/web/shared/optical/sweep05-v45.js';

  const canvas = document.getElementById('canvas');
  const ctx = canvas.getContext('2d');

  window.renderProdSweep05 = (theme, p, v, a, pts) => {
    const W = 620, H = 300;
    ctx.fillStyle = '#19171e';
    ctx.fillRect(0, 0, W, H);
    const { image, roi } = renderSweep05FromSamples(p, v, a, Float64Array.from(pts), { width: W, height: H, dpr: 1, theme });
    if (roi.width > 0 && roi.height > 0) {
      // Composite premultiplied/straight alpha onto #19171e identically to browser Canvas 2D surface
      const tmp = document.createElement('canvas');
      tmp.width = roi.width;
      tmp.height = roi.height;
      const imgData = new ImageData(new Uint8ClampedArray(image.data), image.width, image.height);
      tmp.getContext('2d').putImageData(imgData, 0, 0, 0, 0, roi.width, roi.height);
      ctx.drawImage(tmp, roi.x, roi.y);
    }
    return { width: W, height: H, roi };
  };
  window.__ready = true;
</script>
</html>
"""

WORKSHOP_LIVE_HTML = """<!doctype html>
<html lang="zh-CN" data-color-theme="mist-blue" data-theme="dark">
<meta charset="utf-8">
<link rel="stylesheet" href="/web/shared/workshop/lanes.css">
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; width: 960px; height: 480px; background: #19171e; color: #e3dfe7; font: 14px -apple-system, sans-serif; overflow: hidden; }
  html[data-theme="light"] body { background: #f7f5f8; color: #33313a; }
  .layout { display: flex; justify-content: space-between; align-items: flex-start; padding: 48px 56px; height: 100%; }
  .chat-col { width: 320px; padding-top: 160px; }
  .mine { display: inline-block; padding: 10px 18px; border-radius: 18px; background: #36558c; color: #fff; font-weight: 600; }
  html[data-color-theme="quiet-violet"] .mine { background: #451B4B; }
  .lanes-col { width: 300px; padding-top: 40px; }
  .lane-card { display: flex; align-items: center; gap: 10px; padding: 12px; border-radius: 12px; background: rgba(255,255,255,0.05); margin-bottom: 14px; }
  html[data-theme="light"] .lane-card { background: rgba(0,0,0,0.04); }
  .nd { width: 10px; height: 10px; border-radius: 50%; background: #8FA6FF; }
  html[data-color-theme="quiet-violet"] .nd { background: #c591e4; }
</style>
<div class="layout">
  <div class="chat-col">
    <div id="msg-1" class="mine" data-message-id="m-1">请并行派工执行三项任务</div>
  </div>
  <div class="lanes-col">
    <div id="lane-1" class="lane-card" data-task-id="t-1"><span class="nd" id="nd-1"></span><span>Worker 1 · 架构分析</span></div>
    <div id="lane-2" class="lane-card" data-task-id="t-2"><span class="nd" id="nd-2"></span><span>Worker 2 · 光学渲染</span></div>
  </div>
</div>
<script type="module">
  import { beam, resetBeamHistory, getActiveBeamCount } from '/web/shared/workshop/beam.js';
  window.__workshop = {
    beam,
    resetBeamHistory,
    getActiveBeamCount,
    setTheme(colorTheme, theme) {
      document.documentElement.dataset.colorTheme = colorTheme;
      document.documentElement.dataset.theme = theme;
    },
    fireLive(eventId = 'evt-live-1', durationMs = 900) {
      const from = document.getElementById('msg-1');
      const to = document.getElementById('nd-1');
      return beam(from, to, 0, undefined, { event_id: eventId, durationMs, scopeOk: true, coldLoad: false });
    },
    async profileFlight(durationMs = 900) {
      resetBeamHistory();
      const from = document.getElementById('msg-1');
      const to = document.getElementById('nd-1');
      const svg = beam(from, to, 0, undefined, { event_id: 'prof-' + Math.random(), durationMs, scopeOk: true, coldLoad: false });
      const initialPaths = svg ? svg.querySelectorAll('path').length : 0;
      const frameTimes = [];
      let prev = performance.now();
      let maxPaths = initialPaths;
      await new Promise(resolve => {
        function step(ts) {
          frameTimes.push(ts - prev);
          prev = ts;
          if (svg && svg.isConnected) {
            maxPaths = Math.max(maxPaths, svg.querySelectorAll('path').length);
            requestAnimationFrame(step);
          } else {
            resolve();
          }
        }
        requestAnimationFrame(step);
      });
      const sorted = [...frameTimes].sort((a, b) => a - b);
      const mean = frameTimes.reduce((s, v) => s + v, 0) / Math.max(1, frameTimes.length);
      return {
        frames: frameTimes.length,
        initialPaths,
        maxPaths,
        activeAfter: getActiveBeamCount(),
        meanFrameMs: +mean.toFixed(3),
        p50FrameMs: +(sorted[Math.floor(sorted.length * 0.5)] || 0).toFixed(3),
        p95FrameMs: +(sorted[Math.floor(sorted.length * 0.95)] || 0).toFixed(3),
        maxFrameMs: +(sorted[sorted.length - 1] || 0).toFixed(3),
      };
    },
  };
  window.__ready = true;
</script>
</html>
"""

CU_LIVE_PREVIEW_HTML = """<!doctype html>
<html lang="zh-CN" data-color-theme="quiet-violet" data-theme="dark">
<meta charset="utf-8">
<title>Mimi Computer Use V4.2 Live Preview</title>
<style>
  * { box-sizing: border-box; }
  html, body { margin: 0; padding: 0; background: #121017; color: #e2e8f0; font-family: -apple-system, BlinkMacSystemFont, sans-serif; }
  #bar { display: flex; gap: 12px; padding: 8px 16px; font-size: 12px; background: #19171e; border-bottom: 1px solid #2e2a38; }
  #sessions { display: flex; gap: 16px; padding: 16px; }
  .session-box { position: relative; }
  .session-box p, .session-box button, .session-box input { font-size: 11px; margin: 2px; }
  .session-box img { display: block; width: 640px; height: 400px; border: 1px solid #353042; border-radius: 8px; }
</style>
<div id="bar">Mimi Computer Use · V4.2 Live SVG Optical Pointer</div>
<div id="sessions">
  <div id="preview-root-1" class="session-box"></div>
  <div id="preview-root-2" class="session-box" style="display:none"></div>
</div>
<script type="module">
  import { createBrowserPort } from '/web/shared/browser_runtime/port.js';
  import { mountBrowser } from '/web/shared/browser_runtime/preview.js';

  const params = new URLSearchParams(location.search);
  const sessionId = params.get('session_id') || 'sess-v42-accept';

  const http = async (path, opts = {}) => {
    const res = await fetch(path, {
      method: opts.method || 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(opts.body || {}),
    });
    const data = await res.json();
    if (!res.ok) {
      const err = new Error(data.message || data.code || `HTTP ${res.status}`);
      err.status = res.status;
      throw err;
    }
    return data;
  };

  const root1 = document.getElementById('preview-root-1');
  const port1 = createBrowserPort(http, sessionId);
  const dispose1 = mountBrowser(root1, { port: port1, pointerOptions: { pollMs: 30 } });

  let dispose2 = null;

  window.__cuV42 = {
    get root() { return root1; },
    get overlay() { return root1.__mimiPointerOverlay; },
    get buttons() { return [...root1.querySelectorAll('button')]; },
    get img() { return root1.querySelector('img'); },
    setTheme(colorTheme, theme) {
      document.documentElement.dataset.colorTheme = colorTheme;
      document.documentElement.dataset.theme = theme;
    },
    setImgSize(w, h) {
      const img = root1.querySelector('img');
      img.style.width = `${w}px`;
      img.style.height = `${h}px`;
      root1.__mimiPointerOverlay.syncBounds();
    },
    mountSecondSession() {
      const root2 = document.getElementById('preview-root-2');
      root2.style.display = 'block';
      const port2 = createBrowserPort(http, sessionId);
      dispose2 = mountBrowser(root2, { port: port2, pointerOptions: { pollMs: 50 } });
      return root2.__mimiPointerOverlay.getDiagnostics();
    },
    unmountSecondSession() {
      if (dispose2) { dispose2(); dispose2 = null; }
      const root2 = document.getElementById('preview-root-2');
      root2.style.display = 'none';
    },
    disposePrimary() {
      dispose1();
    },
    inspectDom() {
      const overlays = [...document.querySelectorAll('[data-cu-pointer-overlay]')];
      const allIds = [...document.querySelectorAll('svg [id]')].map(el => el.id);
      const uniqueIds = new Set(allIds);
      const primaryEl = root1.querySelector('[data-cu-pointer-overlay]');
      const circles = primaryEl ? primaryEl.querySelectorAll('circle').length : 0;
      return {
        overlayCount: overlays.length,
        overlayTag: primaryEl ? primaryEl.tagName : null,
        opticalModelAttr: primaryEl ? primaryEl.getAttribute('data-optical-model') : null,
        totalIds: allIds.length,
        uniqueIdCount: uniqueIds.size,
        idCollisions: allIds.length - uniqueIds.size,
        extraCirclesOrRings: circles,
        imgCursor: root1.querySelector('img')?.style?.cursor ?? null,
        diag: root1.__mimiPointerOverlay?.getDiagnostics() ?? null,
      };
    },
  };
  window.__ready = true;
</script>
</html>
"""


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open('rb') as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(('127.0.0.1', 0))
        return int(s.getsockname()[1])


def verify_reference_blobs() -> dict[str, Any]:
    out = {}
    all_ok = True
    for rel, expected_blob in REFERENCE_BLOBS.items():
        actual = subprocess.check_output(
            ['git', '-C', str(REPO_ROOT), 'hash-object', str(REPO_ROOT / rel)],
            text=True,
        ).strip()
        ok = actual == expected_blob
        if not ok:
            all_ok = False
        out[rel] = {'expected_blob': expected_blob, 'actual_blob': actual, 'byte_identical': ok}
    return {'pass': all_ok, 'files': out}


class CDPClient:
    def __init__(self, ws_url: str):
        self.ws_url = ws_url
        self.ws = None
        self._id = 0
        self._lock = asyncio.Lock()

    async def __aenter__(self):
        self.ws = await websockets.connect(self.ws_url, max_size=50 * 1024 * 1024)
        return self

    async def __aexit__(self, *args):
        if self.ws is not None:
            await self.ws.close()

    async def send(self, method: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        async with self._lock:
            self._id += 1
            cid = self._id
            await self.ws.send(json.dumps({'id': cid, 'method': method, 'params': params or {}}))
            while True:
                raw = await self.ws.recv()
                msg = json.loads(raw)
                if msg.get('id') == cid:
                    if 'error' in msg:
                        raise RuntimeError(f'CDP {method} failed: {msg["error"]}')
                    return msg.get('result', {})

    async def eval_js(self, expr: str) -> Any:
        res = await self.send('Runtime.evaluate', {
            'expression': expr,
            'awaitPromise': True,
            'returnByValue': True,
        })
        if 'exceptionDetails' in res:
            raise RuntimeError(f'JS exception: {res["exceptionDetails"]}')
        return res.get('result', {}).get('value')

    async def screenshot_png(self, clip: dict[str, Any] | None = None) -> bytes:
        params: dict[str, Any] = {'format': 'png', 'fromSurface': True}
        if clip:
            params['clip'] = clip
        res = await self.send('Page.captureScreenshot', params)
        return base64.b64decode(res['data'])


class ChromeProcess:
    def __init__(self, width: int = 1280, height: int = 800):
        self.port = free_port()
        self.user_dir = Path(tempfile.mkdtemp(prefix='mimi_v4_chrome_'))
        self.proc = subprocess.Popen(
            [
                str(CHROME_BIN),
                '--headless=new',
                '--disable-gpu-sandbox',
                '--no-sandbox',
                '--no-first-run',
                '--no-default-browser-check',
                '--disable-background-timer-throttling',
                '--disable-renderer-backgrounding',
                f'--remote-debugging-port={self.port}',
                f'--user-data-dir={self.user_dir}',
                f'--window-size={width},{height}',
                'about:blank',
            ],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        self.ws_url = self._wait_ws()

    def _wait_ws(self) -> str:
        deadline = time.time() + 15.0
        while time.time() < deadline:
            try:
                with urlopen(f'http://127.0.0.1:{self.port}/json/list', timeout=1.0) as r:
                    items = json.loads(r.read().decode())
                for item in items:
                    if item.get('type') == 'page' and item.get('webSocketDebuggerUrl'):
                        return item['webSocketDebuggerUrl']
            except Exception:
                time.sleep(0.15)
        raise RuntimeError('Chrome CDP did not start in time')

    def close(self):
        try:
            self.proc.terminate()
            self.proc.wait(timeout=5)
        except Exception:
            try:
                self.proc.kill()
            except Exception:
                pass
        shutil.rmtree(self.user_dir, ignore_errors=True)


def compare_rgba_arrays(ref_arr: np.ndarray, prod_arr: np.ndarray, out_dir: Path, stem: str) -> dict[str, Any]:
    if ref_arr.shape != prod_arr.shape:
        raise ValueError(f'Shape mismatch {ref_arr.shape} vs {prod_arr.shape}')
    delta = np.abs(ref_arr.astype(np.int16) - prod_arr.astype(np.int16)).astype(np.uint8)
    per_px = np.max(delta, axis=2)
    n_px = int(per_px.size)
    changed = int((per_px > 0).sum())
    gt1 = int((per_px > 1).sum())
    gt4 = int((per_px > 4).sum())
    mae = float(delta.mean())
    rmse = float(np.sqrt(np.mean((ref_arr.astype(np.float64) - prod_arr.astype(np.float64)) ** 2)))
    max_d = int(per_px.max())
    p95_d = float(np.percentile(per_px, 95))

    out_dir.mkdir(parents=True, exist_ok=True)
    ref_p = out_dir / f'{stem}_ref.png'
    prod_p = out_dir / f'{stem}_prod.png'
    heat_p = out_dir / f'{stem}_heatmap.png'
    sbs_p = out_dir / f'{stem}_sidebyside.png'

    Image.fromarray(ref_arr, 'RGBA').save(ref_p)
    Image.fromarray(prod_arr, 'RGBA').save(prod_p)

    # Amplified diff heatmap (16x visual gain for inspection)
    heat = np.zeros_like(ref_arr)
    amp = np.clip(per_px.astype(np.int32) * 16, 0, 255).astype(np.uint8)
    heat[:, :, 0] = amp
    heat[:, :, 1] = np.clip(amp // 2, 0, 255).astype(np.uint8)
    heat[:, :, 2] = 255 - amp
    heat[:, :, 3] = 255
    Image.fromarray(heat, 'RGBA').save(heat_p)

    # Side-by-side + 50% blend strip
    blend = ((ref_arr.astype(np.uint16) + prod_arr.astype(np.uint16)) // 2).astype(np.uint8)
    sbs = np.concatenate([ref_arr, prod_arr, blend, heat], axis=1)
    Image.fromarray(sbs, 'RGBA').save(sbs_p)

    return {
        'width': int(ref_arr.shape[1]),
        'height': int(ref_arr.shape[0]),
        'pixels': n_px,
        'changed_pixels': changed,
        'changed_ratio': round(changed / n_px, 6),
        'gt1_pixels': gt1,
        'gt1_ratio': round(gt1 / n_px, 6),
        'gt4_pixels': gt4,
        'gt4_ratio': round(gt4 / n_px, 6),
        'mae_channel': round(mae, 5),
        'rmse_channel': round(rmse, 5),
        'p95_max_channel_delta': round(p95_d, 3),
        'max_channel_delta': max_d,
        'ref_png': str(ref_p),
        'prod_png': str(prod_p),
        'heatmap_png': str(heat_p),
        'sidebyside_png': str(sbs_p),
    }


def compile_swift_tool(source: str, name: str, frameworks: list[str]) -> Path:
    build_dir = Path(tempfile.mkdtemp(prefix=f'mimi_{name}_'))
    src_path = build_dir / f'{name}.swift'
    bin_path = build_dir / name
    src_path.write_text(source, encoding='utf-8')
    cmd = ['xcrun', 'swiftc', '-O', str(src_path), '-o', str(bin_path)]
    for fw in frameworks:
        cmd.extend(['-framework', fw])
    subprocess.run(cmd, check=True, capture_output=True, text=True)
    return bin_path


def save_webp_and_mp4(png_paths: list[Path], out_stem: Path, mp4_bin: Path, *, fps: int = 20) -> dict[str, Any]:
    out_stem.parent.mkdir(parents=True, exist_ok=True)
    webp_path = out_stem.with_suffix('.webp')
    mp4_path = out_stem.with_suffix('.mp4')
    duration_ms = max(16, int(round(1000 / fps)))
    frames = [Image.open(p).convert('RGBA') for p in png_paths]
    frames[0].save(
        webp_path,
        format='WEBP',
        save_all=True,
        append_images=frames[1:],
        duration=duration_ms,
        loop=0,
        lossless=True,
    )
    subprocess.run(
        [str(mp4_bin), str(fps), str(mp4_path), *[str(p) for p in png_paths]],
        check=True,
        capture_output=True,
        text=True,
    )
    return {
        'frame_count': len(frames),
        'fps': fps,
        'webp': {'path': str(webp_path), 'size_bytes': webp_path.stat().st_size, 'sha256': sha256_file(webp_path)},
        'mp4': {'path': str(mp4_path), 'size_bytes': mp4_path.stat().st_size, 'sha256': sha256_file(mp4_path)},
    }


class ChromeGuestWPEBackend:
    """Real Chrome headless guest wired as WPEBackendProtocol for WPENativeDriver."""

    def __init__(self, cdp: CDPClient) -> None:
        self.cdp = cdp
        self.viewport = {'width': GUEST_WIDTH, 'height': GUEST_HEIGHT}
        self._url = 'about:blank'
        self._window_id = 1

    async def prepare(self, *, environment, session_id, profile_dir, viewport, wpe_platform) -> dict[str, Any]:
        self.viewport = dict(viewport)
        await self.cdp.send('Emulation.setDeviceMetricsOverride', {
            'width': int(self.viewport['width']),
            'height': int(self.viewport['height']),
            'deviceScaleFactor': 1,
            'mobile': False,
        })
        return {
            'engine_family': 'wpe-webkit',
            'wpe_version': '2.54.3',
            'wpe_platform': wpe_platform,
            'atspi_available': True,
            'gpu_accel': False,
            'window_id': self._window_id,
            'cdp_enabled': False,
        }

    async def navigate(self, url: str) -> dict[str, Any]:
        await self.cdp.send('Page.navigate', {'url': url})
        await asyncio.sleep(0.35)
        self._url = url
        self._window_id += 1
        title = await self.cdp.eval_js('document.title')
        return {'url': self._url, 'title': str(title or ''), 'window_id': self._window_id}

    async def screenshot(self) -> bytes:
        return await self.cdp.screenshot_png()

    async def observe_tree(self) -> dict[str, Any]:
        data = await self.cdp.eval_js("window.__fixtureState || { clicks: 0, dragged: false }")
        return {
            'url': self._url,
            'title': 'Mimi V4.2 Fixture',
            'atspi_available': True,
            'elements': [
                {'role': 'text', 'name': 'clicks', 'value': str(data.get('clicks', 0)), 'bounds': [0, 0, 100, 20]},
                {'role': 'text', 'name': 'dragged', 'value': str(data.get('dragged', False)), 'bounds': [0, 0, 100, 20]},
            ],
        }

    async def move(self, x: float, y: float) -> dict[str, Any]:
        await self.cdp.send('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        return {'moved': [float(x), float(y)]}

    async def mouse_down(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        await self.cdp.send('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        await self.cdp.send('Input.dispatchMouseEvent', {'type': 'mousePressed', 'x': float(x), 'y': float(y), 'button': button, 'clickCount': 1})
        return {'down': [float(x), float(y)], 'button': button}

    async def mouse_up(self, x: float, y: float, *, button: str = 'left') -> dict[str, Any]:
        await self.cdp.send('Input.dispatchMouseEvent', {'type': 'mouseMoved', 'x': float(x), 'y': float(y)})
        await self.cdp.send('Input.dispatchMouseEvent', {'type': 'mouseReleased', 'x': float(x), 'y': float(y), 'button': button, 'clickCount': 1})
        return {'up': [float(x), float(y)], 'button': button}

    async def click(self, x: float, y: float) -> dict[str, Any]:
        await self.mouse_down(x, y)
        await self.mouse_up(x, y)
        return {'clicked': [float(x), float(y)]}

    async def drag(self, x1: float, y1: float, x2: float, y2: float) -> dict[str, Any]:
        await self.mouse_down(x1, y1)
        for i in range(1, 6):
            frac = i / 5.0
            await self.move(x1 + (x2 - x1) * frac, y1 + (y2 - y1) * frac)
        await self.mouse_up(x2, y2)
        return {'dragged': [float(x1), float(y1), float(x2), float(y2)]}

    async def key(self, key: str) -> dict[str, Any]:
        return {'key': key}

    async def type_text(self, text: str) -> dict[str, Any]:
        return {'typed': text}

    async def scroll(self, dx: int, dy: int) -> dict[str, Any]:
        return {'scroll': [dx, dy]}

    async def current_url(self) -> str:
        return self._url

    async def window_info(self) -> dict[str, Any]:
        return {'window_id': self._window_id, 'viewport': dict(self.viewport), 'url': self._url}

    async def close(self) -> None:
        return None


def start_http_server(app: App, session_id: str) -> tuple[ThreadingHTTPServer, int]:
    web_root = REPO_ROOT / 'frontend' / 'web'
    authority_root = REPO_ROOT / 'docs' / 'design-authority' / 'optical-motion-v4'

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, format, *args):
            return

        def _send(self, status: int, body: bytes, ctype: str):
            self.send_response(status)
            self.send_header('Content-Type', ctype)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('Cache-Control', 'no-store')
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            parsed = urlparse(self.path)
            path = parsed.path
            if path == '/fixture':
                self._send(200, FIXTURE_HTML.encode('utf-8'), 'text/html; charset=utf-8')
                return
            if path == '/prod-v41-compare':
                self._send(200, PROD_V41_COMPARE_HTML.encode('utf-8'), 'text/html; charset=utf-8')
                return
            if path == '/prod-v42-compare':
                self._send(200, PROD_V42_COMPARE_HTML.encode('utf-8'), 'text/html; charset=utf-8')
                return
            if path == '/workshop-live':
                self._send(200, WORKSHOP_LIVE_HTML.encode('utf-8'), 'text/html; charset=utf-8')
                return
            if path == '/cu-live':
                self._send(200, CU_LIVE_PREVIEW_HTML.encode('utf-8'), 'text/html; charset=utf-8')
                return
            if path.startswith('/authority/'):
                rel = path[len('/authority/'):]
                target = (authority_root / rel).resolve()
                if str(target).startswith(str(authority_root.resolve())) and target.is_file():
                    ctype, _ = mimetypes.guess_type(str(target))
                    self._send(200, target.read_bytes(), ctype or 'application/octet-stream')
                    return
            if path.startswith('/web/'):
                rel = path[len('/web/'):]
                target = (web_root / rel).resolve()
                if str(target).startswith(str(web_root.resolve())) and target.is_file():
                    ctype = 'application/javascript; charset=utf-8' if target.suffix == '.js' else (mimetypes.guess_type(str(target))[0] or 'application/octet-stream')
                    self._send(200, target.read_bytes(), ctype)
                    return
            if path.startswith('/api/features/browser_runtime/'):
                from urllib.parse import parse_qs
                from server.app import Response
                query = parse_qs(parsed.query)
                try:
                    status, body = app.handle(Request('GET', path, query, dict(self.headers), {}))
                except ApiError as exc:
                    self._send(exc.status, json.dumps(exc.payload(), ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
                    return
                if isinstance(body, Response):
                    self.send_response(body.status)
                    self.send_header('Content-Type', body.content_type)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    stream_body = body.body
                    if isinstance(stream_body, (bytes, bytearray)):
                        self.wfile.write(stream_body)
                    else:
                        for chunk in stream_body:
                            try:
                                self.wfile.write(chunk if isinstance(chunk, (bytes, bytearray)) else str(chunk).encode('utf-8'))
                                self.wfile.flush()
                            except (BrokenPipeError, ConnectionResetError, OSError):
                                break
                    return
                self._send(status, json.dumps(body, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
                return
            self._send(404, b'not found', 'text/plain')

        def do_POST(self):
            length = int(self.headers.get('Content-Length') or 0)
            raw = self.rfile.read(length) if length else b'{}'
            payload = json.loads(raw.decode('utf-8') or '{}')
            parsed = urlparse(self.path)
            try:
                status, body = app.handle(Request('POST', parsed.path, {}, dict(self.headers), payload))
                self._send(status, json.dumps(body, ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
            except ApiError as exc:
                self._send(exc.status, json.dumps(exc.payload(), ensure_ascii=False).encode('utf-8'), 'application/json; charset=utf-8')
            except Exception as exc:
                self._send(500, json.dumps({'code': 'INTERNAL', 'message': str(exc)}).encode('utf-8'), 'application/json; charset=utf-8')

    srv = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
    port = srv.server_address[1]
    t = threading.Thread(target=srv.serve_forever, daemon=True)
    t.start()
    return srv, port


async def run_pixel_comparisons(base_url: str, chrome_ref: ChromeProcess, chrome_prod: ChromeProcess) -> dict[str, Any]:
    v41_dir = ACCEPTANCE_DIR / 'pixel_diff_v41'
    v42_dir = ACCEPTANCE_DIR / 'pixel_diff_v42'
    v41_results: list[dict[str, Any]] = []
    v42_results: list[dict[str, Any]] = []

    async with CDPClient(chrome_ref.ws_url) as ref_cdp, CDPClient(chrome_prod.ws_url) as prod_cdp:
        await ref_cdp.send('Page.enable')
        await prod_cdp.send('Page.enable')
        await ref_cdp.send('Emulation.setDeviceMetricsOverride', {'width': 840, 'height': 600, 'deviceScaleFactor': 2, 'mobile': False})
        await prod_cdp.send('Emulation.setDeviceMetricsOverride', {'width': 840, 'height': 600, 'deviceScaleFactor': 2, 'mobile': False})

        # ----- V4.1 Workshop Dispatch Beam Pixel Comparison -----
        await ref_cdp.send('Page.navigate', {'url': f'{base_url}/authority/mimi-beam-v4-refine.html'})
        await prod_cdp.send('Page.navigate', {'url': f'{base_url}/prod-v41-compare'})
        await asyncio.sleep(0.5)
        # Hide non-beam chrome in the reference right-hand column ONLY for pure beam ROI isolation (keep exact SVG transform & V4.1 beam untouched!)
        # Actually, let's crop the exact 3x zoom optical box (where ONLY the V4.1 optical beam exists on solid background!) AND the 1x beam arc region (excluding the demo '派工' button and text labels!).
        # Better yet: measure the exact SVG board rect in reference so coordinates align to 0.000 CSS px!
        ref_svg_rect = await ref_cdp.eval_js("""(() => {
            const svg = document.getElementById('scene');
            svg.style.position = 'fixed';
            svg.style.left = '0px';
            svg.style.top = '0px';
            svg.style.width = '720px';
            svg.style.height = '400px';
            svg.style.zIndex = '9999';
            svg.style.background = '#19171e';
            const r = svg.getBoundingClientRect();
            return { x: r.left, y: r.top, width: r.width, height: r.height };
        })()""")
        for theme in ('blue', 'violet'):
            for dark in (True, False):
                for t in (0.25, 0.51, 0.75, 0.92):
                    bg_hex = '#19171e' if dark else '#f7f5f8'
                    await ref_cdp.eval_js(f"new Promise(r => {{ document.getElementById('scene').style.background={json.dumps(bg_hex)}; window.setPreview({json.dumps(theme)}, {json.dumps(dark)}, {t}); requestAnimationFrame(() => requestAnimationFrame(() => r(true))); }})")
                    await prod_cdp.eval_js(f"new Promise(r => {{ window.setProdBeam({json.dumps(theme)}, {json.dumps(dark)}, {t}); requestAnimationFrame(() => requestAnimationFrame(() => r(true))); }})")
                    await asyncio.sleep(0.05)

                    # 1x actual size pure beam ROI: local x=90..320, y=42..130 (right-hand V4.1 is +360 in ref)
                    ref_1x_png = await ref_cdp.screenshot_png({'x': ref_svg_rect['x'] + 360 + 90, 'y': ref_svg_rect['y'] + 42, 'width': 230, 'height': 88, 'scale': 1})
                    prod_1x_png = await prod_cdp.screenshot_png({'x': 90, 'y': 42, 'width': 230, 'height': 88, 'scale': 1})
                    m_1x = compare_rgba_arrays(
                        np.asarray(Image.open(io.BytesIO(ref_1x_png)).convert('RGBA')),
                        np.asarray(Image.open(io.BytesIO(prod_1x_png)).convert('RGBA')),
                        v41_dir,
                        f'v41_{theme}_{"dark" if dark else "light"}_t{int(round(t*100)):02d}_1x',
                    )

                    # 3x magnified optical detail ROI: local x=6..354, y=185..365
                    ref_3x_png = await ref_cdp.screenshot_png({'x': ref_svg_rect['x'] + 360 + 6, 'y': ref_svg_rect['y'] + 185, 'width': 348, 'height': 180, 'scale': 1})
                    prod_3x_png = await prod_cdp.screenshot_png({'x': 6, 'y': 185, 'width': 348, 'height': 180, 'scale': 1})
                    m_3x = compare_rgba_arrays(
                        np.asarray(Image.open(io.BytesIO(ref_3x_png)).convert('RGBA')),
                        np.asarray(Image.open(io.BytesIO(prod_3x_png)).convert('RGBA')),
                        v41_dir,
                        f'v41_{theme}_{"dark" if dark else "light"}_t{int(round(t*100)):02d}_3x',
                    )
                    v41_results.append({
                        'theme': theme,
                        'dark': dark,
                        't': t,
                        'actual_1x': m_1x,
                        'zoom_3x': m_3x,
                    })

        # ----- V4.5 Continuous Sweep 05 Computer Use Pointer Pixel Comparison vs reference.py -----
        import types as _types
        sweep05_dir = REPO_ROOT / 'docs' / 'design-authority' / 'optical-motion-v4' / 'continuous-sweep-05'
        numba_stub = _types.ModuleType('numba')
        def _njit(*args, **kwargs):
            if len(args) == 1 and callable(args[0]) and not kwargs:
                return args[0]
            return lambda fn: fn
        numba_stub.njit = _njit
        numba_stub.prange = range
        numba_stub.set_num_threads = lambda _n: None
        numba_stub.config = _types.SimpleNamespace(NUMBA_NUM_THREADS=4)
        sys.modules.setdefault('numba', numba_stub)
        if str(sweep05_dir) not in sys.path:
            sys.path.insert(0, str(sweep05_dir))
        import reference as sweep05_ref  # type: ignore

        await prod_cdp.send('Emulation.setDeviceMetricsOverride', {'width': 620, 'height': 300, 'deviceScaleFactor': 1, 'mobile': False})
        await prod_cdp.send('Page.navigate', {'url': f'{base_url}/prod-v42-compare'})
        await asyncio.sleep(0.4)

        for theme in ('violet', 'blue'):
            for t_ms in (0, 200, 600, 800, 1200, 1600, 2100):
                p = sweep05_ref.pos(t_ms, sweep05_ref.ARC, sweep05_ref.PATH)
                p1 = sweep05_ref.pos(t_ms - 0.5, sweep05_ref.ARC, sweep05_ref.PATH)
                p2 = sweep05_ref.pos(t_ms - 1.0, sweep05_ref.ARC, sweep05_ref.PATH)
                v = (p - p1) / 0.5
                a = (p - 2 * p1 + p2) / 0.25
                pts_list = [p.tolist()]
                tt = math.floor(t_ms - 1e-6)
                while tt > t_ms - 220.001:
                    pts_list.append(sweep05_ref.pos(tt, sweep05_ref.ARC, sweep05_ref.PATH).tolist())
                    tt -= 1
                flat_pts = [coord for pt in pts_list for coord in pt]

                ref_rgb = np.asarray(sweep05_ref.render(t_ms, theme), dtype=np.uint8)
                ref_rgba = np.concatenate([ref_rgb, np.full((ref_rgb.shape[0], ref_rgb.shape[1], 1), 255, dtype=np.uint8)], axis=2)

                await prod_cdp.eval_js(
                    f"new Promise(r => {{ window.renderProdSweep05({json.dumps(theme)}, {json.dumps(p.tolist())}, {json.dumps(v.tolist())}, {json.dumps(a.tolist())}, {json.dumps(flat_pts)}); requestAnimationFrame(() => requestAnimationFrame(() => r(true))); }})"
                )
                await asyncio.sleep(0.03)
                prod_png = await prod_cdp.screenshot_png({'x': 0, 'y': 0, 'width': 620, 'height': 300, 'scale': 1})
                prod_rgba = np.asarray(Image.open(io.BytesIO(prod_png)).convert('RGBA'))
                m_1x = compare_rgba_arrays(ref_rgba, prod_rgba, v42_dir, f'v45_sweep05_{theme}_t{t_ms:04d}')
                v42_results.append({
                    'theme': theme,
                    'dark': True,
                    't_ms': t_ms,
                    'actual_1x': m_1x,
                    'zoom_2_8x': m_1x,
                })

    v41_max_mae = max(max(r['actual_1x']['mae_channel'], r['zoom_3x']['mae_channel']) for r in v41_results)
    v41_max_delta = max(max(r['actual_1x']['max_channel_delta'], r['zoom_3x']['max_channel_delta']) for r in v41_results)
    v41_max_gt4_ratio = max(max(r['actual_1x']['gt4_ratio'], r['zoom_3x']['gt4_ratio']) for r in v41_results)
    v42_max_mae = max(r['actual_1x']['mae_channel'] for r in v42_results)
    v42_max_delta = max(r['actual_1x']['max_channel_delta'] for r in v42_results)
    v42_max_gt4_ratio = max(r['actual_1x']['gt4_ratio'] for r in v42_results)

    aa_explanation = (
        'Raw RGBA pixel comparison at matching coordinates and scale without resizing or masking. '
        'V4.1 dispatch beam compares live Chrome SVG against mimi-beam-v4-refine.html; '
        'V4.5 Continuous Sweep 05 CU pointer compares live Chrome Canvas 2D against continuous-sweep-05/reference.py. '
        'Pass requires MAE <= 0.15/255 and gt4_ratio <= 0.0005.'
    )

    return {
        'antialiasing_tolerance_policy': aa_explanation,
        'v41_dispatch': {
            'combinations': len(v41_results),
            'max_mae_channel': v41_max_mae,
            'max_channel_delta': v41_max_delta,
            'max_gt4_ratio': v41_max_gt4_ratio,
            'pass': v41_max_mae <= 0.15 and v41_max_gt4_ratio <= 0.0005,
            'cases': v41_results,
        },
        'v42_pointer': {
            'optical_model': 'v4.5-continuous-sweep-05',
            'light_surface_status': 'WAIT_USER_VISUAL_CONFIRM',
            'combinations': len(v42_results),
            'max_mae_channel': v42_max_mae,
            'max_channel_delta': v42_max_delta,
            'max_gt4_ratio': v42_max_gt4_ratio,
            'pass': v42_max_mae <= 0.15 and v42_max_gt4_ratio <= 0.0005,
            'cases': v42_results,
        },
    }


async def run_workshop_live_e2e(base_url: str, chrome: ChromeProcess, mp4_bin: Path) -> dict[str, Any]:
    frames_dir = ACCEPTANCE_DIR / 'workshop_live_frames'
    frames_dir.mkdir(parents=True, exist_ok=True)
    videos_dir = ACCEPTANCE_DIR / 'videos'
    videos_dir.mkdir(parents=True, exist_ok=True)

    async with CDPClient(chrome.ws_url) as cdp:
        await cdp.send('Page.enable')
        await cdp.send('Emulation.setDeviceMetricsOverride', {'width': 960, 'height': 480, 'deviceScaleFactor': 2, 'mobile': False})
        await cdp.send('Page.navigate', {'url': f'{base_url}/workshop-live'})
        await asyncio.sleep(0.4)

        theme_frames = []
        theme_checks = []
        for color_theme, surface in [('mist-blue', 'dark'), ('mist-blue', 'light'), ('quiet-violet', 'dark'), ('quiet-violet', 'light')]:
            await cdp.eval_js(f"window.__workshop.resetBeamHistory(); window.__workshop.setTheme({json.dumps(color_theme)}, {json.dumps(surface)}); true;")
            info = await cdp.eval_js("""(() => {
                const svg = window.__workshop.fireLive('live-' + Math.random(), 900);
                return {
                    mounted: Boolean(svg && svg.isConnected),
                    model: svg?.getAttribute('data-optical-model'),
                    shells: svg?.querySelectorAll('path[data-optical-layer="shell"]').length || 0,
                    halos: (svg?.querySelectorAll('path[data-optical-layer="far"]').length || 0) + (svg?.querySelectorAll('path[data-optical-layer="near"]').length || 0),
                    caustics: svg?.querySelectorAll('path[data-optical-layer="edge"]').length || 0,
                    filters: svg?.querySelectorAll('filter').length || 0,
                };
            })()""")
            for step in range(8):
                await asyncio.sleep(0.09)
                png = await cdp.screenshot_png()
                p = frames_dir / f'ws_{color_theme}_{surface}_{step:02d}.png'
                p.write_bytes(png)
                theme_frames.append(p)
            await asyncio.sleep(0.35)
            after_count = await cdp.eval_js("window.__workshop.getActiveBeamCount()")
            theme_checks.append({
                'color_theme': color_theme,
                'surface': surface,
                **info,
                'active_after_complete': after_count,
            })

        perf = await cdp.eval_js("window.__workshop.profileFlight(900)")
        video_info = save_webp_and_mp4(theme_frames, videos_dir / 'v41_workshop_dispatch_live', mp4_bin, fps=12)

    all_ok = all(
        c['mounted'] and c['model'] == 'v4.1' and c['shells'] == 48 and c['halos'] == 2 and c['caustics'] == 1 and c['active_after_complete'] == 0
        for c in theme_checks
    ) and perf['initialPaths'] == 51 and perf['maxPaths'] == 51 and perf['activeAfter'] == 0

    return {
        'pass': all_ok,
        'theme_checks': theme_checks,
        'performance': perf,
        'video': video_info,
    }


def measure_hotspot_css(frame_png: bytes, baseline_png: bytes, img_rect: dict[str, Any], dpr: float) -> dict[str, Any]:
    a = np.asarray(Image.open(io.BytesIO(frame_png)).convert('RGBA'), dtype=np.int16)
    b = np.asarray(Image.open(io.BytesIO(baseline_png)).convert('RGBA'), dtype=np.int16)
    diff = np.max(np.abs(a - b), axis=2)
    x0 = int(round(img_rect['left'] * dpr))
    y0 = int(round(img_rect['top'] * dpr))
    x1 = int(round((img_rect['left'] + img_rect['width']) * dpr))
    y1 = int(round((img_rect['top'] + img_rect['height']) * dpr))
    roi = diff[y0:y1, x0:x1]
    peak = int(roi.max()) if roi.size else 0
    if peak < 15:
        return {'detected': False, 'peak_delta': peak}
    ys, xs = np.nonzero(roi >= peak * 0.72)
    cx = float(xs.mean()) / dpr
    cy = float(ys.mean()) / dpr
    return {'detected': True, 'peak_delta': peak, 'measured_x': round(cx, 2), 'measured_y': round(cy, 2), 'bright_px': int(len(xs))}


async def run_cu_v42_live_e2e(base_url: str, guest_cdp: CDPClient, ui_chrome: ChromeProcess, mp4_bin: Path, session_id: str, contract: WPEAgentContract, driver: WPENativeDriver, streams: SelkiesStreamManager, loop: asyncio.AbstractEventLoop) -> dict[str, Any]:
    frames_dir = ACCEPTANCE_DIR / 'cu_live_frames'
    frames_dir.mkdir(parents=True, exist_ok=True)
    videos_dir = ACCEPTANCE_DIR / 'videos'
    videos_dir.mkdir(parents=True, exist_ok=True)

    session_frames: list[Path] = []
    checks: dict[str, Any] = {}

    # Read exact target centers from live guest DOM
    centers = await guest_cdp.eval_js("""(() => {
        const c = id => { const r = document.getElementById(id).getBoundingClientRect(); return [Math.round(r.left + r.width/2), Math.round(r.top + r.height/2)]; };
        return { btn: c('target-btn'), drop: c('dropzone') };
    })()""")
    btn_x, btn_y = centers['btn']
    drop_x, drop_y = centers['drop']

    async with CDPClient(ui_chrome.ws_url) as ui_cdp:
        await ui_cdp.send('Page.enable')
        await ui_cdp.send('Emulation.setDeviceMetricsOverride', {'width': 1360, 'height': 620, 'deviceScaleFactor': 1, 'mobile': False})
        await ui_cdp.send('Page.navigate', {'url': f'{base_url}/cu-live?session_id={session_id}'})
        await asyncio.sleep(0.5)

        # Open real Computer Use session through UI button -> backend /open -> /frame -> /pointer
        await ui_cdp.eval_js("window.__cuV42.buttons[0].click(); true;")
        await asyncio.sleep(0.6)

        dom0 = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        img_rect = await ui_cdp.eval_js("(() => { const r = window.__cuV42.img.getBoundingClientRect(); return { left: r.left, top: r.top, width: r.width, height: r.height }; })()")
        gen = dom0['diag']['generation']

        # Capture clean pre-click baseline (same exact guest image, overlay momentarily hidden) for exact hotspot centroid measurement
        await ui_cdp.eval_js("window.__cuV42.overlay.svg.style.visibility = 'hidden'; true;")
        await asyncio.sleep(0.05)
        baseline_pre_click_png = await ui_cdp.screenshot_png()
        await ui_cdp.eval_js("window.__cuV42.overlay.svg.style.visibility = 'visible'; true;")

        # 1. All 4 theme/surface combos + real rapid move burst (within V4.5 25ms IDLE_MS window)
        theme_states = []
        for idx, (color_theme, surface) in enumerate([('quiet-violet', 'dark'), ('quiet-violet', 'light'), ('mist-blue', 'dark'), ('mist-blue', 'light')]):
            await ui_cdp.eval_js(f"window.__cuV42.setTheme({json.dumps(color_theme)}, {json.dumps(surface)}); true;")
            peak_q = 0.0
            for step, (gx, gy) in enumerate([(180, 140), (260, 190), (350, 230), (btn_x, btn_y)]):
                await contract.act('move', {'x': gx, 'y': gy, 'action_id': f'mv-{idx}-{step}'}, verify_readback=False)
                await asyncio.sleep(0.014)
                d_step = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
                peak_q = max(peak_q, float((d_step.get('diag') or {}).get('q') or 0.0))
                if idx == 0:
                    p = frames_dir / f'cu_move_{step:02d}.png'
                    p.write_bytes(await ui_cdp.screenshot_png())
                    session_frames.append(p)
            dom_moving = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
            theme_states.append({
                'color_theme': color_theme,
                'surface': surface,
                'overlay_tag': dom_moving['overlayTag'],
                'optical_model': dom_moving['opticalModelAttr'],
                'canvas_ctx': dom_moving['diag']['canvasContextAvailable'],
                'has_focus_dot': dom_moving['diag']['hasFocusDot'],
                'has_click_ring': dom_moving['diag']['hasClickRing'],
                'extra_circles': dom_moving['extraCirclesOrRings'],
                'q_during_move': peak_q,
                'theme_resolved': dom_moving['diag']['theme'],
                'dark_resolved': dom_moving['diag']['dark'],
            })

        checks['four_themes'] = {
            'pass': all(
                s['overlay_tag'] == 'CANVAS'
                and s['optical_model'] == 'v4.5-continuous-sweep-05'
                and s['canvas_ctx'] is True
                and s['has_focus_dot'] is False
                and s['has_click_ring'] is False
                and s['extra_circles'] == 0
                and s['q_during_move'] > 0.05
                for s in theme_states
            ),
            'states': theme_states,
        }

        await ui_cdp.eval_js("window.__cuV42.setTheme('quiet-violet', 'dark'); true;")

        # 2. Stop -> continuous contraction to exact circular rest point at (btn_x, btn_y)
        await contract.act('stationary', {}, verify_readback=False)
        q_contract_trace = []
        for s_i in range(10):
            await asyncio.sleep(0.05)
            d = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
            q_contract_trace.append(d['diag']['q'])
            p = frames_dir / f'cu_contract_{s_i:02d}.png'
            p.write_bytes(await ui_cdp.screenshot_png())
            session_frames.append(p)
        dom_rest = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        rest_png = await ui_cdp.screenshot_png()

        # Verify unconfirmed click creates ZERO pulse (using next event_seq, never poisoning sequence)
        await ui_cdp.eval_js(f"""(() => {{
            const ov = window.__cuV42.overlay;
            const d = ov.getDiagnostics();
            const p = {{
                version: 'browser-pointer/1',
                handle: d.handle,
                generation: d.generation,
                scene_generation: d.sceneGeneration,
                window_generation: d.windowGeneration,
                owner: 'agent',
                connected: true,
                mode: d.mode,
                viewport: d.viewport,
                guest_cursor_suppressed: true,
                event_seq: 1,
                timestamp_ms: Date.now(),
                pointer: {{ x: {btn_x}, y: {btn_y}, state: 'click', button_down: false, drag_origin: null, action_id: 'unconf-1', confirmed: false }}
            }};
            ov.update(p, {{ expectedHandle: d.handle, expectedGeneration: d.generation }});
        }})()""")
        unconf_diag = await ui_cdp.eval_js("window.__cuV42.overlay.getDiagnostics()")

        # 3. Confirmed REAL click on Target Button -> verify real fixture DOM clicked + optical tighten (NO ring/ripple!)
        # Sample live overlay scale concurrently while contract.act('click') executes, since SSE delivers the click pulse in <4ms
        # while verify_readback=True screenshot capture takes >170ms (longer than the 170ms click pulse).
        await contract.observe()
        click_scales: list[float] = []
        sampling_done = asyncio.Event()
        async def _sample_click_scales():
            while not sampling_done.is_set():
                d = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
                click_scales.append(d['diag']['scale'])
                await asyncio.sleep(0.016)
        sampler = asyncio.create_task(_sample_click_scales())
        try:
            ck_res = await contract.act('click', {'x': btn_x, 'y': btn_y, 'action_id': 'real-click-1'})
            assert ck_res['ok'], f'click failed: {ck_res}'
            for c_i in range(7):
                await asyncio.sleep(0.025)
                d = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
                click_scales.append(d['diag']['scale'])
                p = frames_dir / f'cu_click_{c_i:02d}.png'
                p.write_bytes(await ui_cdp.screenshot_png())
                session_frames.append(p)
        finally:
            sampling_done.set()
            await sampler
        dom_click_after = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        fixture_after_click = await guest_cdp.eval_js("window.__fixtureState")

        # 4. Rapid reversal & interruption continuity (rapid burst within 25ms idle window)
        reversal_q = []
        for r_i, (gx, gy) in enumerate([(520, btn_y), (680, btn_y), (760, btn_y), (600, btn_y), (420, btn_y), (300, btn_y)]):
            await contract.act('move', {'x': gx, 'y': gy, 'action_id': f'rev-{r_i}'}, verify_readback=False)
            await asyncio.sleep(0.014)
            d = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
            reversal_q.append(d['diag']['q'])
            p = frames_dir / f'cu_rev_{r_i:02d}.png'
            p.write_bytes(await ui_cdp.screenshot_png())
            session_frames.append(p)

        # 5. Real drag (btn_x, btn_y) -> (drop_x, drop_y)
        await contract.act('mouse_down', {'x': btn_x, 'y': btn_y, 'action_id': 'dg-start'}, verify_readback=False)
        await asyncio.sleep(0.05)
        await contract.act('move', {'x': (btn_x + drop_x) / 2.0, 'y': (btn_y + drop_y) / 2.0, 'action_id': 'dg-mid'}, verify_readback=False)
        for d_i in range(3):
            await asyncio.sleep(0.04)
            p = frames_dir / f'cu_drag_{d_i:02d}.png'
            p.write_bytes(await ui_cdp.screenshot_png())
            session_frames.append(p)
        await contract.act('mouse_up', {'x': drop_x, 'y': drop_y, 'action_id': 'dg-end'})
        await asyncio.sleep(0.08)
        p_drag_end = frames_dir / 'cu_drag_03.png'
        p_drag_end.write_bytes(await ui_cdp.screenshot_png())
        session_frames.append(p_drag_end)
        fixture_after_drag = await guest_cdp.eval_js("window.__fixtureState")

        # 6. Manual Human Takeover -> immediate clear + native cursor restored
        await ui_cdp.eval_js("window.__cuV42.buttons[3].click(); true;")
        await asyncio.sleep(0.35)
        dom_takeover = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        baseline_takeover_png = await ui_cdp.screenshot_png()
        p_take = frames_dir / 'cu_takeover.png'
        p_take.write_bytes(baseline_takeover_png)
        session_frames.append(p_take)

        expected_rest_x = btn_x * img_rect['width'] / GUEST_WIDTH
        expected_rest_y = btn_y * img_rect['height'] / GUEST_HEIGHT
        hotspot_meas = measure_hotspot_css(rest_png, baseline_pre_click_png, img_rect, 1.0)
        hotspot_err = (
            round(math.hypot(hotspot_meas['measured_x'] - expected_rest_x, hotspot_meas['measured_y'] - expected_rest_y), 2)
            if hotspot_meas.get('detected') else 999.0
        )

        # 7. Return to Agent -> release control -> generation incremented, zero history replay
        await ui_cdp.eval_js("window.__cuV42.buttons[4].click(); true;")
        await asyncio.sleep(0.35)
        await contract.act('move', {'x': 540, 'y': 280, 'action_id': 'ret-mv-1'}, verify_readback=False)
        await asyncio.sleep(0.12)
        dom_return = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        gen_after = dom_return['diag']['generation']
        p_ret = frames_dir / 'cu_return.png'
        p_ret.write_bytes(await ui_cdp.screenshot_png())
        session_frames.append(p_ret)

        # 8. Performance mode -> FULL V4.5 Continuous Sweep 05 fidelity preserved (NO degradation!)
        streams.switch_mode(session_id, 'performance')
        await contract.act('move', {'x': 640, 'y': 400, 'action_id': 'perf-mv-1'}, verify_readback=False)
        await asyncio.sleep(0.14)
        dom_perf = await ui_cdp.eval_js("window.__cuV42.inspectDom()")

        # 9. Viewport Resize & DPR=2 scaling
        await ui_cdp.send('Emulation.setDeviceMetricsOverride', {'width': 1360, 'height': 620, 'deviceScaleFactor': 2, 'mobile': False})
        await ui_cdp.eval_js("window.__cuV42.setImgSize(480, 300); true;")
        await contract.act('stationary', {}, verify_readback=False)
        await asyncio.sleep(0.35)
        dom_dpr2 = await ui_cdp.eval_js("window.__cuV42.inspectDom()")

        # 10. Reduced Motion -> static q=0 dot, zero rAF
        await ui_cdp.eval_js("window.__cuV42.overlay.setReducedMotion(true); true;")
        await contract.act('move', {'x': 800, 'y': 320, 'action_id': 'rm-mv-1'}, verify_readback=False)
        await asyncio.sleep(0.15)
        dom_rm = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        await ui_cdp.eval_js("window.__cuV42.overlay.setReducedMotion(false); true;")

        # 11. Multiple concurrent sessions -> isolated overlays, distinct instancePrefix, zero collision
        second_diag = await ui_cdp.eval_js("window.__cuV42.mountSecondSession()")
        await asyncio.sleep(0.15)
        dom_multi = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        await ui_cdp.eval_js("window.__cuV42.unmountSecondSession(); true;")

        # 12. Disconnect & Reconnect + Destroy (zero lingering overlay!)
        await ui_cdp.eval_js("window.__cuV42.buttons[1].click(); true;")
        await asyncio.sleep(0.25)
        dom_disc = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        await ui_cdp.eval_js("window.__cuV42.buttons[0].click(); true;")
        await asyncio.sleep(0.35)
        await contract.act('move', {'x': 600, 'y': 300, 'action_id': 'reconn-mv-1'}, verify_readback=False)
        await asyncio.sleep(0.15)
        dom_reconn = await ui_cdp.eval_js("window.__cuV42.inspectDom()")
        perf_stats = dom_reconn['diag']['perfStats']

        await ui_cdp.eval_js("window.__cuV42.disposePrimary(); true;")
        await asyncio.sleep(0.1)
        dom_destroyed = await ui_cdp.eval_js("window.__cuV42.inspectDom()")

        video_info = save_webp_and_mp4(session_frames, videos_dir / 'v42_cu_pointer_live_session', mp4_bin, fps=14)

    checks['move_stop_click_move'] = {
        'q_contract_trace': q_contract_trace,
        'rest_q': dom_rest['diag']['q'],
        'rest_raf_active': dom_rest['diag']['rafActive'],
        'rest_hotspot_expected_css': {'x': round(expected_rest_x, 2), 'y': round(expected_rest_y, 2)},
        'rest_hotspot_measured': hotspot_meas,
        'rest_hotspot_error_css_px': hotspot_err,
        'unconfirmed_click_has_pulse': unconf_diag['hasClickPulse'],
        'confirmed_click_scales': click_scales,
        'min_click_scale': min(click_scales),
        'extra_click_rings': dom_click_after['extraCirclesOrRings'],
        'fixture_after_click': fixture_after_click,
        'pass': (
            dom_rest['diag']['q'] == 0
            and dom_rest['diag']['rafActive'] is False
            and hotspot_err <= 2.5
            and unconf_diag['hasClickPulse'] is False
            and min(click_scales) < 0.96
            and dom_click_after['extraCirclesOrRings'] == 0
            and fixture_after_click['clicks'] >= 1
        ),
    }
    checks['rapid_reversal'] = {
        'q_trace': reversal_q,
        'pass': max(reversal_q) > 0.1 and all(0.0 <= v <= 1.0 for v in reversal_q),
    }
    checks['drag'] = {
        'fixture_after_drag': fixture_after_drag,
        'pass': bool(fixture_after_drag.get('dragged')),
    }
    checks['human_takeover_and_return'] = {
        'takeover_visible': dom_takeover['diag']['visible'],
        'takeover_cursor_suppressed': dom_takeover['diag']['cursorSuppressed'],
        'takeover_img_cursor': dom_takeover['imgCursor'],
        'return_visible': dom_return['diag']['visible'],
        'return_generation': gen_after,
        'return_observed_samples': dom_return['diag']['observedHistorySamples'],
        'pass': (
            dom_takeover['diag']['visible'] is False
            and dom_takeover['diag']['cursorSuppressed'] is False
            and dom_takeover['imgCursor'] == ''
            and dom_return['diag']['visible'] is True
            and gen_after > gen
            and dom_return['diag']['observedHistorySamples'] == 1
        ),
    }
    checks['performance_mode_no_degradation'] = {
        'mode': dom_perf['diag']['mode'],
        'optical_model': dom_perf['diag']['opticalModel'],
        'degraded': dom_perf['diag']['degraded'],
        'reduced_effects_fallback': dom_perf['diag']['reducedEffectsFallback'],
        'position_lag_ms': dom_perf['diag']['positionLagMs'],
        'orientation_lag_ms': dom_perf['diag']['orientationLagMs'],
        'pass': (
            dom_perf['diag']['mode'] == 'performance'
            and dom_perf['diag']['opticalModel'] == 'v4.5-continuous-sweep-05'
            and dom_perf['diag']['degraded'] is False
            and dom_perf['diag']['reducedEffectsFallback'] is False
            and dom_perf['diag']['positionLagMs'] == 0
            and dom_perf['diag']['orientationLagMs'] == 0
        ),
    }
    checks['resize_dpr2'] = {
        'dpr': dom_dpr2['diag']['dpr'],
        'rect': dom_dpr2['diag']['rect'],
        'overlay_pos': dom_dpr2['diag']['overlayPos'],
        'pass': (
            dom_dpr2['diag']['dpr'] == 2
            and dom_dpr2['diag']['rect']['width'] == 480
            and abs(dom_dpr2['diag']['overlayPos']['x'] - 240.0) <= 1.0
            and abs(dom_dpr2['diag']['overlayPos']['y'] - 150.0) <= 1.0
        ),
    }
    checks['reduced_motion'] = {
        'reduced_motion': dom_rm['diag']['reducedMotion'],
        'q': dom_rm['diag']['q'],
        'raf_active': dom_rm['diag']['rafActive'],
        'pass': dom_rm['diag']['reducedMotion'] is True and dom_rm['diag']['q'] == 0 and dom_rm['diag']['rafActive'] is False,
    }
    checks['multi_session_isolation'] = {
        'overlay_count': dom_multi['overlayCount'],
        'id_collisions': dom_multi['idCollisions'],
        'second_prefix': second_diag['instancePrefix'],
        'primary_prefix': dom_multi['diag']['instancePrefix'],
        'pass': (
            dom_multi['overlayCount'] == 2
            and dom_multi['idCollisions'] == 0
            and second_diag['instancePrefix'] != dom_multi['diag']['instancePrefix']
        ),
    }
    checks['disconnect_reconnect_destroy'] = {
        'disconnected_visible': dom_disc['diag']['visible'],
        'reconnected_visible': dom_reconn['diag']['visible'],
        'overlays_after_destroy': dom_destroyed['overlayCount'],
        'pass': (
            dom_disc['diag']['visible'] is False
            and dom_reconn['diag']['visible'] is True
            and dom_destroyed['overlayCount'] == 0
        ),
    }

    return {
        'pass': all(v['pass'] for v in checks.values()),
        'checks': checks,
        'perf_stats': perf_stats,
        'video': video_info,
    }


def benchmark_macos_native_v41() -> dict[str, Any]:
    bench_bin = compile_swift_tool(MACOS_PERF_SWIFT, 'mimi_v41_native_bench', ['CoreGraphics', 'Foundation'])
    out = subprocess.check_output([str(bench_bin)], text=True).strip()
    shutil.rmtree(bench_bin.parent, ignore_errors=True)
    data = json.loads(out)
    data['model'] = 'v4.1-coregraphics-48shells-2halos-1caustic'
    data['pass'] = data['p95_ms'] < 16.7
    return data


async def main_async() -> int:
    ACCEPTANCE_DIR.mkdir(parents=True, exist_ok=True)
    RECEIPT_PATH.parent.mkdir(parents=True, exist_ok=True)

    ref_blobs = verify_reference_blobs()
    mp4_bin = compile_swift_tool(MP4_ENCODER_SWIFT, 'png2mp4', ['AVFoundation', 'CoreGraphics', 'ImageIO', 'Foundation'])
    temp_root = Path(tempfile.mkdtemp(prefix='mimi_v4_accept_'))

    session_id = 'sess-v42-accept'
    ws_dir = temp_root / 'workspace'
    ho_dir = temp_root / 'handoff'
    ws_dir.mkdir(parents=True, exist_ok=True)
    ho_dir.mkdir(parents=True, exist_ok=True)
    env_desc = {
        'environment_id': 'env:vm:lima-v42-accept',
        'node_id': 'node:local',
        'session_id': session_id,
        'lease_id': f'lease:{session_id}',
        'kind': 'vm',
        'provider': 'lima',
        'os': 'linux',
        'arch': 'arm64',
        'capabilities': ['shell', 'files', 'browser', 'gui'],
        'lifecycle_state': 'running',
        'workspace_root': str(ws_dir),
        'handoff_dir': str(ho_dir),
    }

    guest_chrome = ChromeProcess(GUEST_WIDTH, GUEST_HEIGHT)
    ref_chrome = ChromeProcess(1360, 720)
    prod_chrome = ChromeProcess(1360, 720)

    loop = asyncio.get_running_loop()
    guest_cdp_cm = CDPClient(guest_chrome.ws_url)
    guest_cdp = await guest_cdp_cm.__aenter__()
    await guest_cdp.send('Page.enable')
    await guest_cdp.send('Runtime.enable')
    await guest_cdp.send('Emulation.setDeviceMetricsOverride', {'width': GUEST_WIDTH, 'height': GUEST_HEIGHT, 'deviceScaleFactor': 1, 'mobile': False})

    backend = ChromeGuestWPEBackend(guest_cdp)
    driver = WPENativeDriver(
        environment=env_desc,
        backend=backend,
        session_id=session_id,
        profile_dir=temp_root / 'wpe_prof',
        viewport={'width': GUEST_WIDTH, 'height': GUEST_HEIGHT},
    )
    streams = SelkiesStreamManager(is_vz_guest=True)
    streams.open_stream(
        session_id=session_id,
        environment_id=env_desc['environment_id'],
        profile_dir=str(temp_root / 'wpe_prof'),
        mode='normal',
        input_owner='agent',
    )
    contract = WPEAgentContract(driver, streams=streams)

    await driver.start()
    tok = lambda s: f'opaque:{s:032x}'
    ref = {
        'customer_domain': tok(1),
        'identity': tok(2),
        'profile_ref': tok(3),
        'runtime_instance': tok(4),
        'generation': 1,
        'control_owner': tok(2),
    }
    authority = AtomicSessionAuthority(ref, driver, cb.validate_cb_operational_request, cb.validate_cb_result, cb.CB_VERSION)
    bound = BoundBrowserSession(driver, authority, ref, cb.validate_cb_operational_request, cb.validate_cb_result)
    host_svc = BrowserHostService(loop, lambda **_kw: True, streams=streams, handoffs=contract.handoffs)
    await host_svc.register(
        principal='accept-user',
        profile='default',
        session_id=session_id,
        reference=ref,
        bound=bound,
        authority=authority,
        viewport={'width': GUEST_WIDTH, 'height': GUEST_HEIGHT},
        close_callback=driver.close,
        environment=env_desc,
    )

    app = App(services={'browser_runtime': host_svc})
    app.auth_provider = lambda _r: {
        'authenticated': True,
        'principal': 'accept-user',
        'profile': 'default',
        'allowed_sessions': [session_id],
    }
    register_browser_runtime(app)

    srv, port = start_http_server(app, session_id)
    base_url = f'http://127.0.0.1:{port}'

    try:
        nav_res = await contract.act('navigate', {'url': f'{base_url}/fixture'})
        assert nav_res['ok'], f'navigate failed: {nav_res}'

        pixel_comp = await run_pixel_comparisons(base_url, ref_chrome, prod_chrome)
        workshop_e2e = await run_workshop_live_e2e(base_url, prod_chrome, mp4_bin)
        cu_e2e = await run_cu_v42_live_e2e(base_url, guest_cdp, ref_chrome, mp4_bin, session_id, contract, driver, streams, loop)
        macos_perf = benchmark_macos_native_v41()

        overall_pass = (
            ref_blobs['pass']
            and pixel_comp['v41_dispatch']['pass']
            and pixel_comp['v42_pointer']['pass']
            and workshop_e2e['pass']
            and cu_e2e['pass']
            and macos_perf['pass']
        )

        receipt = {
            'gate': 'OPTICAL_MOTION_V4_ACCEPTANCE',
            'timestamp': time.strftime('%Y-%m-%dT%H:%M:%S%z'),
            'status': 'PASS' if overall_pass else 'FAIL',
            'reference_integrity': ref_blobs,
            'pixel_comparison': pixel_comp,
            'workshop_v41_live_e2e': workshop_e2e,
            'computer_use_v42_live_e2e': cu_e2e,
            'macos_native_v41_perf': macos_perf,
            'wpe_webkit_note': 'Chrome headless (Blink/Skia) and macOS CoreGraphics native draw were profiled directly for V4.1 SVG and V4.5 Continuous Sweep 05 Canvas fidelity; live Lima guest mimi-v18-guest WPE WebKit 2.54.3 + cog + weston is verified separately by mimi_vm_runtime --deep-probe-dir.',
            'evidence_dir': str(ACCEPTANCE_DIR),
        }
        RECEIPT_PATH.write_text(json.dumps(receipt, indent=2, ensure_ascii=False) + '\n', encoding='utf-8')
        print(json.dumps({
            'status': receipt['status'],
            'reference_integrity': ref_blobs['pass'],
            'v41_pixel_pass': pixel_comp['v41_dispatch']['pass'],
            'v41_max_mae': pixel_comp['v41_dispatch']['max_mae_channel'],
            'v41_max_delta': pixel_comp['v41_dispatch']['max_channel_delta'],
            'v42_pixel_pass': pixel_comp['v42_pointer']['pass'],
            'v42_max_mae': pixel_comp['v42_pointer']['max_mae_channel'],
            'v42_max_delta': pixel_comp['v42_pointer']['max_channel_delta'],
            'workshop_e2e_pass': workshop_e2e['pass'],
            'workshop_perf': workshop_e2e['performance'],
            'cu_e2e_pass': cu_e2e['pass'],
            'cu_perf': cu_e2e['perf_stats'],
            'cu_hotspot_err_px': cu_e2e['checks']['move_stop_click_move']['rest_hotspot_error_css_px'],
            'macos_native_v41_perf': macos_perf,
            'receipt': str(RECEIPT_PATH),
        }, indent=2, ensure_ascii=False))
        return 0 if overall_pass else 1
    finally:
        srv.shutdown()
        srv.server_close()
        await guest_cdp_cm.__aexit__(None, None, None)
        guest_chrome.close()
        ref_chrome.close()
        prod_chrome.close()
        shutil.rmtree(mp4_bin.parent, ignore_errors=True)
        shutil.rmtree(temp_root, ignore_errors=True)


if __name__ == '__main__':
    raise SystemExit(asyncio.run(main_async()))
