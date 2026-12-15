import asyncio
import csv
import io
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path
from typing import Optional, Tuple

import discord
from discord.ext import commands
import gdown
from google import genai

# ---------------------------------------------------------
# CONFIGURATION & API KEYS
# ---------------------------------------------------------
RWR_JUDGE_ROLE_NAME = os.getenv("RWR_JUDGE_ROLE_NAME", "Gemini Judge & Jury").strip()
RWR_BOT_LABEL = os.getenv("RWR_BOT_LABEL", "RWR-Bot-4").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
RWR_DISCORD_TOKEN = os.getenv("RWR_DISCORD_TOKEN", "").strip()
DISCORD_TOKEN = (os.getenv("DISCORD_TOKEN") or os.getenv("DISCORD_BOT_TOKEN") or RWR_DISCORD_TOKEN).strip()
DISCORD_REVIEW_WEBHOOK = os.getenv("DISCORD_REVIEW_WEBHOOK", "").strip()

# Dedicated Judge/Audit channels & BYOK Coach Q&A channel
JUDGE_CHANNEL_ID = int(os.getenv("RWR_JUDGE_CHANNEL_ID", "1581086716591218760"))
JUDGE_CHANNEL_NAME = os.getenv("RWR_JUDGE_CHANNEL_NAME", "rwr-judge-jury").strip().lower()
RANK_JUDGE_CHANNEL_NAME = os.getenv("RANK_JUDGE_CHANNEL_NAME", "rank-judge-jury").strip().lower()
COACH_CHANNEL_NAME = os.getenv("BYOK_COACH_CHANNEL_NAME", "byok-coach_gemini").strip().lower()
WEBHOOK_OPS_CHANNEL_NAME = os.getenv("WEBHOOK_OPS_CHANNEL_NAME", "discord_review_webhook").strip().lower()

FEED_ONLY_CHANNELS = {
    "reaction_world_records-dot-com",
    "ranked-reaction",
    "verified-sub150ms-runs",
}

WORKER_BASE_URL = os.getenv(
    "RWR_WORKER_URL",
    "https://submilli-relay.00twitchy1972.workers.dev",
).strip().rstrip("/")
WORKER_SUBMIT_PATH = os.getenv("RWR_WORKER_SUBMIT_PATH", "/api/leaderboard/submit").strip()
WORKER_API_KEY = os.getenv("RWR_WORKER_API_KEY", "").strip()
AUTO_PUBLISH = os.getenv("RWR_AUTO_PUBLISH", "true").strip().lower() in ("1", "true", "yes")

if not GEMINI_API_KEY or not DISCORD_TOKEN:
    raise RuntimeError(
        "Set GEMINI_API_KEY and DISCORD_TOKEN (or DISCORD_BOT_TOKEN) environment variables before starting SubMilliBot."
    )

# Supported forum channel matching keywords
FORENSIC_FORUM_KEYWORD = "handcam-forensics"
COACHING_FORUM_KEYWORD = "mechanics"
RANKED_FORUM_KEYWORD = "ranked"
AIM_FORUM_KEYWORD = "aim-trainer"

# Initialize Google GenAI SDK Client
client = genai.Client(api_key=GEMINI_API_KEY)

# Initialize Discord Intents (Requires 'Server Members' & 'Message Content' Intents)
intents = discord.Intents.default()
intents.message_content = True
intents.members = True
bot = commands.Bot(command_prefix="!", intents=intents)

# ---------------------------------------------------------
# SYSTEM PROMPTS
# ---------------------------------------------------------
FORENSIC_PROMPT = """
You are an elite esports telemetry auditor and forensic input integrity analyst.
Your objective is to inspect gameplay footage alongside physical input feeds (handcam or controller physical telemetry) to detect macros, external scripts, digital injection, or desync tampering.

Analyze the footage and provide:
1. Peripheral Presence & Posture:
   - Identify physical input device (mouse, hall-effect keyboard, or controller).
   - Evaluate visible physical actuation integrity (finger position, trigger compression, physical micro-movements).
2. Actuation & Temporal Synchronization:
   - Audit hand/finger physical actuation timing relative to on-screen reticle motion or in-game fire events.
   - Note any observable input latency mismatch, anomalous instantaneous reticle snaps without preparatory hand motion, or unnatural actuation delays.
3. Cadence & Macro Analysis:
   - Screen for unnaturally uniform rhythm intervals (macro cadence) or erratic cursor teleportation inconsistent with human wrist/arm movement.
4. Final Verdict:
   - Conclude clearly with either **[VERIFIED OFFICIAL]** or **[FLAGGED FOR REVIEW]**, followed by specific timestamps and factual observations.
"""

COACHING_PROMPT = """
You are an elite Valorant/FPS tactical coach and esports biomechanics specialist.
Your objective is to provide a high-signal, surgical breakdown of the player's mechanics, positioning, and spatial decision-making.

CRITICAL FOUNDATION - USER PROVIDED METADATA:
- CHECK THE USER MESSAGE/THREAD TIME for submitted details such as Rank', 'Agent', 'Map', or 'Side'.
- If the user provided these details, TREAT THEM AS ABSOLUTE GROUND TRUTH. Do not override them.
- If not provided by the user and the HUD is ambiguous/dull, state what you observe and advise them to include (Rank, Agent, Map, Side) in future submissions for pinpoint accuracy.

ANALYSIS GUIDELWES FOR MAPS ID HUD:
1. MAP & CALLOUTS: Do not invent callouts (e.g., 'Tube', 'Switch') unless they are 100% verified on that specific map. If unsure, describe the physical direction (e.g., "right choke", "backside angle", main approach").
2. ROUND CONTEXT: Recognize whether the player is on Defense or Attack. If playing Defense before the Spike is down, do not treat it as a post-plant engagement.

ANALYSIS OUTPUT FORMAT:
1. Context Summary:
   - Map | Agent | Side (Attack/Defense) | Round State (pulled from user notes or HUD)
2. Mechanical & Kevryss Aim Assessment:
   - Crosshair placement, flick deceleration, counter-strafing, peek intention, recoil control.
3. Tactical & Spatial Execution:
   - Angle isolation, spacing relative to cover, decision-making under pressure, utility usage.
4. Actionable Drills & Targeted Workarounds:
   - 2 to 3 direct, mechanical or positional exercises tailored specifically to this player's tendencies.
"""

AIM_COACH_PROMPT = """
You are the SubMilliRT Elite Aim Training Replay Coach and Biomechanics Specialist.
Your objective is to analyze screen replays and handcam feeds from aim trainers (Aimlabs, KovaaKs, Oblivity, In-Game Aim Scenarios) to deliver surgical, high-signal mechanical critiques.

Analyze the performance across these 5 technical pillars:

1. Kinematic Form & Grip Mechanics (Handcam / Physical):
   - Grip style (Claw, Fingertip, Palm) and visible tension level (look for whitening knuckles, excessive forearm friction, or fluid glide).
   - Pivot utilization: Is the player using wrist articulation for micro-adjustments and elbow/forearm for wide sweeps, or over-relying on one pivot?

2. Deceleration & Stopping Power (Flick Mechanics):
   - Assess initial flick acceleration vs. terminal deceleration.
   - Note over-flicks (lack of friction control/stopping power) or under-flicks requiring a sluggish second micro-adjustment.
   - Evaluate pathing: Is the line between targets straight and direct, or curved/jagged?

3. Tracking Dynamics (Smoothness vs. Reactivity):
   - Identify whether tracking is purely reactive (responding to target velocity changes) or predictive (guessing/leading the target).
   - Evaluate jitter, micro-stutters, and visual target tracking (is the crosshair glued to the silhouette or bouncing along edges?).

4. Switching & Cadence Discipline:
   - Cadence rhythm: Is target acquisition metronomic and steady, or erratic and rushed?
   - Target prioritization: Does the player clear optimal cluster routes, or take jagged, high-travel paths between targets?

5. Prescribed Benchmark Protocol & Target Drills:
   - Provide 2-3 precise benchmark drills (name exact KovaaKs/Aimlabs tasks or playlist recommendations).
   - Specify explicit technique constraints (e.g., "Force 95%+ accuracy before scaling speed", "Focus on 0.2mm fingertip micro-adjustments").
"""

REACTION_COACH_PROMPT = """
You are the SubMilliRT Elite Reaction Latency & Biomechanics Specialist.
Your objective is to analyze screen replays and handcam feeds from visual reaction tests to diagnose latency bottlenecks and prescribe mechanical and physiological refinements.

Analyze the performance across these 5 core pillars:

1. Finger Priming & Pre-Travel Mechanics (Physical Handcam):
   - Analyze finger positioning relative to the switch or mouse button. Is the pad resting directly on the shell with zero air gap, or is there hover/floating air travel wasting milliseconds?
   - Evaluate pre-loading: Is the player pre-compressing the switch spring up to the tactile threshold, or slamming from a dead rest?

2. Motor Unit Recruitment & Kinetic Chain:
   - Identify pivot articulation: Is actuation originating cleanly from the metacarpophalangeal (MCP) knuckle joint, or does it engage excessive wrist/forearm tension?
   - Screen for antagonistic muscle co-contraction (whitening knuckles, clenching non-clicking fingers, or forearm stiffness) that delays motor unit recruitment.

3. Visual Processing & Gaze Strategy:
   - Screen fixation: Does the player display relaxed ambient visual focus (broad field across the stimulus zone) or strained foveal tunnel vision causing blink hesitation and eye fatigue?
   - Note micro-anticipations or ocular flinches before the visual change occurs.

4. Fatigue, Blink Cadence & Trial Degradation:
   - Note consistency across trials: Does latency decay toward the end of the set due to ocular dryness, breath-holding, or tension build-up?
   - Identify whether the player resets their physical posture between trials.

5. Prescribed Refinements & Drills:
   - 2-3 actionable mechanical or physiological cues (e.g., breathing synchronization, switch pre-load tension, or knuckle-pivot isolation drills).
"""

BENCHMARK_PROMPT = """
You are the official SubMilliRT Benchmark Integrity Auditor.
Your objective is to audit an uncut 15-trial visual reaction time test submission.

Verification Rules:
1. Handcam & Physical Actuation Integrity:
   - Handcam is ONLY mandatory for Podium tiers (Sub-140ms Mouse, Sub-155ms Controller).
   - If NO handcam is present:
     * For non-podium tiers (Diamond, Platinum, Gold, Silver): Mark Physical Actuation Integrity as "PASS / NOT REQUIRED (Screen-only submission for non-podium tier)" and do NOT fail the run.
     * Never declare or infer a missing handcam as a fake, looped, or static video feed.
   - If handcam IS present: Confirm the finger/hand depress matches the on-screen stimulus and reaction timestamps.

2. Continuity: Verify the screen recording is continuous, uncut, and has no pauses, frame skips, or splice artifacts between trials.
3. Tamper Screening: Confirm no automated scripts, memory hacks, or bot overlays are triggering the trials.

4. Final Verdict:
   - Conclude your audit with exactly **[VERIFIED OFFICIAL]** if the test is legitimate and meets requirements for its tier.
   - If any clear tampering, splicing, or cutting is found, conclude with **[FLAGGED FOR REVIEW]**.
"""

COACH_SYSTEM_PROMPT = (
    "You are Coach Gemini for SubMilli / Reaction World Records. "
    "Answer questions clearly and concisely about BYOK setup (keys stay local in browser storage; "
    "never sent to SubMilli servers), speed tiers (<150ms FAST green, <165ms SHARP blue, "
    "<185ms STEADY amber, 215ms+ SLOW orange/red, <100ms FOUL), trimmed mean vs. fastest hit, "
    "trial counts (10, 25, 50, 100), divisions, and binary verification (VERIFIED vs. FLAGGED_REMOVED). "
    "Direct packet/score submissions to rwr-judge-jury or rank-judge-jury, and remind players "
    "to hit Reset Run if they enter a room/mode by accident. Never repeat or store raw API keys."
)

# ---------------------------------------------------------
# RANKED BENCHMARK SCORING & STAGING ENGINE
# ---------------------------------------------------------
TIER_ROLES = [
    (120.0, "Sub-120ms: Apex Inhuman"),
    (130.0, "Sub-130ms: Neural Apex"),
    (140.0, "Sub-140ms: SubMilli Elite"),
    (150.0, "Sub-150ms: Fast / Diamond Reflex"),
    (165.0, "Sub-165ms: Sharp / Platinum Reflex"),
    (185.0, "Sub-185ms: Steady / Gold Reflex"),
    (215.0, "215ms+: Slow / Standard"),
]

PENDING_RWR_RUNS: dict[str, dict] = {}
VERIFIED_RWR_RUNS: dict[str, dict] = {}


def is_judge_jury_channel(channel: discord.abc.Messageable) -> bool:
    if isinstance(channel, discord.DMChannel):
        return False
    if JUDGE_CHANNEL_ID and getattr(channel, "id", None) == JUDGE_CHANNEL_ID:
        return True
    name = (getattr(channel, "name", "") or "").lower()
    parent_name = ""
    if isinstance(channel, discord.Thread) and channel.parent:
        parent_name = (channel.parent.name or "").lower()
    return bool(
        JUDGE_CHANNEL_NAME
        and (JUDGE_CHANNEL_NAME in name or (parent_name and JUDGE_CHANNEL_NAME in parent_name))
    )


def extract_trial_values_from_csv(csv_text: str) -> list[float]:
    data_lines = [
        line for line in (csv_text or "").strip().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not data_lines:
        return []
    reader = csv.DictReader(data_lines)
    rts: list[float] = []
    for row in reader:
        val = (
            row.get("reaction_time_ms")
            or row.get("rt_ms")
            or row.get("latency_ms")
            or row.get("Trial RT (ms)")
            or row.get("RT (ms)")
            or row.get("RT")
            or row.get("ReactionTime")
        )
        if val is not None and str(val).strip() != "":
            try:
                rts.append(float(str(val).strip()))
            except ValueError:
                continue
    return rts


def stage_run_to_review_webhook(
    pre_verification: dict,
    player_label: str,
    tier_label: Optional[str] = None,
    source_channel: Optional[str] = None,
    proof_summary: Optional[str] = None,
) -> tuple[bool, str]:
    status = pre_verification.get("status", "UNKNOWN")
    if status == "FLAGGED":
        return False, "Skipped staging: run is FLAGGED."

    if not DISCORD_REVIEW_WEBHOOK:
        return False, "DISCORD_REVIEW_WEBHOOK is not set."

    color_map = {
        "PRE_VERIFIED": 0x22C55E,
        "NEEDS_FURTHER_REVIEW": 0xF59E0B,
    }
    embed = {
        "title": f"RWR Review Queue - {status}",
        "color": color_map.get(status, 0x3B82F6),
        "fields": [
            {"name": "Player", "value": player_label or "Unknown", "inline": True},
            {"name": "Mode", "value": "Static 50mm Pure Visual", "inline": True},
            {"name": "Tier", "value": tier_label or "Unassigned", "inline": True},
            {
                "name": "Trials",
                "value": f"{pre_verification.get('trial_count', 0)} / {pre_verification.get('target_trials', 0)}",
                "inline": True,
            },
            {
                "name": "Trimmed Mean",
                "value": f"{pre_verification.get('trimmed_mean_ms', 'N/A')} ms",
                "inline": True,
            },
            {
                "name": "Source",
                "value": source_channel or "Discord / In-Game",
                "inline": True,
            },
            {
                "name": "Pre-Verify Reasons",
                "value": ", ".join(pre_verification.get("reasons", [])) or "none",
                "inline": False,
            },
            {
                "name": "Proof / Notes",
                "value": proof_summary or "None provided",
                "inline": False,
            },
        ],
    }

    payload = json.dumps({"embeds": [embed]}).encode("utf-8")
    req = urllib.request.Request(
        DISCORD_REVIEW_WEBHOOK,
        data=payload,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "SubMilliBot/1.0",
        },
        method="POST",
    )

    def _send() -> tuple[bool, str]:
        with urllib.request.urlopen(req, timeout=10) as resp:
            if 200 <= resp.status < 300:
                return True, f"Staged {status} run to review webhook."
            return False, f"Webhook returned HTTP {resp.status}."

    try:
        return _send()
    except Exception as exc:
        return False, f"Failed staging to review webhook: {exc}"


def evaluate_static_50mm_pre_verification(
    trials: list[float],
    target_trials: int,
    mode_name: str = "Static 50mm Pure Visual",
    has_video_proof: bool = False,
    trimmed_mean_ms: Optional[float] = None,
) -> dict:
    valid_trials = [float(x) for x in trials if isinstance(x, (int, float)) and float(x) > 0]
    allowed_blocks = {10, 25, 50, 100}

    if not valid_trials or target_trials not in allowed_blocks:
        return {
            "status": "FLAGGED",
            "reasons": ["invalid_trial_count_or_block_size"],
            "trial_count": len(valid_trials),
            "target_trials": target_trials,
        }

    false_starts = [rt for rt in valid_trials if rt < 100.0]
    if false_starts:
        return {
            "status": "FLAGGED",
            "reasons": [f"false_start_detected ({min(false_starts):.1f} ms)"],
            "trial_count": len(valid_trials),
            "target_trials": target_trials,
        }

    if len(valid_trials) != target_trials:
        return {
            "status": "NEEDS_FURTHER_REVIEW",
            "reasons": [f"trial_count_mismatch ({len(valid_trials)}/{target_trials})"],
            "trial_count": len(valid_trials),
            "target_trials": target_trials,
        }

    computed_mean = (
        float(trimmed_mean_ms)
        if trimmed_mean_ms is not None
        else sum(valid_trials) / len(valid_trials)
    )

    if computed_mean < 140.0 and not has_video_proof:
        return {
            "status": "NEEDS_FURTHER_REVIEW",
            "reasons": ["sub_140ms_without_video_proof"],
            "trial_count": len(valid_trials),
            "target_trials": target_trials,
            "trimmed_mean_ms": round(computed_mean, 2),
        }

    return {
        "status": "PRE_VERIFIED",
        "reasons": [f"clean_{mode_name.lower().replace(' ', '_')}_{target_trials}_trials"],
        "trial_count": len(valid_trials),
        "target_trials": target_trials,
        "trimmed_mean_ms": round(computed_mean, 2),
    }


def calculate_submillirt_tier(csv_text: str) -> Tuple[Optional[str], float, str]:
    data_lines = [
        line for line in csv_text.strip().splitlines()
        if not line.strip().startswith("#")
    ]
    if not data_lines:
        return None, 0.0, "Telemetry CSV is empty or only contained metadata comment lines."

    rts = extract_trial_values_from_csv(csv_text)
    if len(rts) < 5:
        return None, 0.0, f"Incomplete submission: Found {len(rts)} valid trials. At least 5 trials are required."

    total_count = len(rts)
    sorted_rts = sorted(rts)

    if total_count >= 20:
        trimmed_set = sorted_rts[2:-2]
        trim_desc = (
            f"Outliers Removed: 2 Fastest (`{sorted_rts[0]:.1f} ms`, `{sorted_rts[1]:.1f} ms`) | "
            f"2 Slowest (`{sorted_rts[-2]:.1f} ms`, `{sorted_rts[-1]:.1f} ms`)"
        )
    elif total_count >= 10:
        trimmed_set = sorted_rts[1:-1]
        trim_desc = f"Outliers Removed: 1 Fastest (`{sorted_rts[0]:.1f} ms`) | 1 Slowest (`{sorted_rts[-1]:.1f} ms`)"
    else:
        trimmed_set = sorted_rts
        trim_desc = "No outlier trim applied (Raw set)"

    trimmed_mean = sum(trimmed_set) / len(trimmed_set)

    sub_100 = [rt for rt in rts if rt < 100.0]
    if sub_100:
        return None, min(sub_100), f"**DISQUALIFIED:** Anticipation / False Start detected (`{min(sub_100):.1f} ms` < 100.0 ms threshold)."

    is_controller = "controller" in csv_text.lower() or "gamepad" in csv_text.lower()
    offset = 15.0 if is_controller else 0.0

    qualifying_role = "Sub-200ms: Silver / Standard"
    for threshold, role_name in TIER_ROLES:
        if trimmed_mean < (threshold + offset):
            qualifying_role = role_name
            break

    summary = (
        f"**{total_count}-Trial SubMilliRT Telemetry Breakdown:**\n"
        f"- Raw Range: `{sorted_rts[0]:.1f} ms` - `{sorted_rts[-1]:.1f} ms`\n"
        f"- {trim_desc}\n"
        f"- **Trimmed Mean ({len(trimmed_set)} samples):** `{trimmed_mean:.2f} ms`\n"
        f"- **Target Role Tier:** `{qualifying_role}`\n"
    )
    return qualifying_role, trimmed_mean, summary


# ---------------------------------------------------------
# PACKET PARSING & CLOUDFLARE WORKER REGISTRY SYNC
# ---------------------------------------------------------
RWR_STEAM_ID = os.getenv("RWR_STEAM_ID", "76561198000000000").strip()

WORKER_ALLOWED_DIVISIONS = {
    "static_visual",
    "static_visual_10",
    "static_visual_25",
    "static_visual_50",
    "static_visual_100",
    "static_tone",
    "dynamic_micro_12mm",
    "dynamic_micro_25mm",
    "dynamic_micro_50mm",
    "dynamic_medium_12mm",
    "dynamic_medium_25mm",
    "dynamic_medium_50mm",
    "dynamic_full_12mm",
    "dynamic_full_25mm",
    "dynamic_full_50mm",
    "kinetic_linear_slow_25mm",
    "static",
    "dynamic",
    "kinetic",
    "ace",
}


def _normalize_worker_division(candidate: str, fallback: str = "static_visual") -> str:
    clean = (candidate or "").strip().lower()
    if clean == "dynamic_med_25mm":
        clean = "dynamic_medium_25mm"
    if clean in WORKER_ALLOWED_DIVISIONS:
        return clean
    return fallback


def _extract_csv_rows(csv_text: str) -> list[dict]:
    data_lines = [
        line for line in (csv_text or "").strip().splitlines()
        if line.strip() and not line.strip().startswith("#")
    ]
    if not data_lines:
        return []
    reader = csv.DictReader(data_lines)
    rows: list[dict] = []
    for raw_row in reader:
        row = {
            (k or "").strip().lower(): (v or "").strip()
            for k, v in raw_row.items()
            if k is not None
        }
        time_str = (
            row.get("reaction_time_ms")
            or row.get("split_ms")
            or row.get("rt_ms")
            or row.get("latency_ms")
            or row.get("trial rt (ms)")
            or row.get("rt (ms)")
            or row.get("rt")
            or row.get("reactiontime")
            or ""
        )
        rt_val: Optional[float] = None
        if time_str:
            try:
                rt_val = float(time_str)
            except ValueError:
                rt_val = None

        outcome = (row.get("outcome") or row.get("status") or "").lower()
        hit_raw = row.get("hit", "")
        is_hit: Optional[bool] = None
        if hit_raw in ("1", "true", "yes"):
            is_hit = True
        elif hit_raw in ("0", "false", "no"):
            is_hit = False
        elif outcome == "hit":
            is_hit = True
        elif outcome in ("foul", "miss"):
            is_hit = False

        rows.append({
            "rt": rt_val,
            "hit": is_hit,
            "is_foul": outcome == "foul",
            "is_miss": outcome == "miss",
        })
    return rows


def extract_trial_values_from_csv(csv_text: str) -> list[float]:
    return [
        float(r["rt"])
        for r in _extract_csv_rows(csv_text)
        if r["rt"] is not None and not r["is_foul"]
    ]


def _resolve_mode_score_and_rank(
    mode: str,
    raw_tm: Optional[float],
    best_ms: Optional[float],
    hits: int,
    fouls: int,
    misses: int,
    total_trials: int,
    target_mm: Optional[float],
    board_span: str,
    spawn_cue: str,
    meta_tier: str,
) -> tuple[Optional[float], str]:
    if meta_tier and meta_tier.strip().upper() not in ("", "VERIFIED", "UNRANKED"):
        tier_label = meta_tier.strip().upper()
    else:
        tier_label = "UNRANKED"

    if raw_tm is None or raw_tm <= 0:
        return None, tier_label

    denom = total_trials if total_trials > 0 else (hits + fouls + misses)
    acc_pct = ((hits / denom) * 100.0) if denom > 0 else 100.0

    if mode == "static":
        adj = raw_tm * (1.12 if acc_pct < 80.0 else 1.0)
        if tier_label == "UNRANKED":
            if adj < 120:
                tier_label = "APEX INHUMAN"
            elif adj < 130:
                tier_label = "NEURAL APEX (GM)"
            elif adj < 135:
                tier_label = "ELITE CONTENDER"
            elif adj < 140:
                tier_label = "SUBMILLI ELITE"
            elif adj < 145:
                tier_label = "MASTER REACTION"
            elif adj < 150:
                tier_label = "DIAMOND REACTION"
            elif adj < 165:
                tier_label = "PLATINUM REACTION"
            elif adj < 180:
                tier_label = "GOLD REACTION"
            elif adj < 200:
                tier_label = "SILVER / STANDARD"
            else:
                tier_label = "BRONZE / ENTRY"
        return round(adj, 2), tier_label

    if mode == "dynamic":
        mm = target_mm if target_mm is not None else 25.0
        span = (board_span or "micro").lower()
        span_factor = 0.88 if span == "full" else (0.94 if span in ("medium", "med") else 1.0)
        size_factor = 0.92 if mm <= 15 else (1.04 if mm >= 45 else 1.0)
        acc_factor = 1.08 if acc_pct < 80.0 else 1.0
        eff = raw_tm * span_factor * size_factor * acc_factor
        if tier_label == "UNRANKED":
            if eff < 170:
                tier_label = "APEX INHUMAN"
            elif eff < 185:
                tier_label = "NEURAL APEX (GM)"
            elif eff < 200:
                tier_label = "SUBMILLI ELITE"
            elif eff < 215:
                tier_label = "DIAMOND REACTION"
            elif eff < 230:
                tier_label = "PLATINUM REACTION"
            elif eff < 245:
                tier_label = "GOLD REACTION"
            elif eff < 260:
                tier_label = "SILVER / STANDARD"
            else:
                tier_label = "BRONZE / ENTRY"
        return round(eff, 2), tier_label

    if mode == "kinetic":
        mm = target_mm if target_mm is not None else 25.0
        size_factor = 0.96 if mm <= 12 else (1.04 if mm >= 50 else 1.0)
        acc_factor = 1.15 if acc_pct < 80.0 else 1.0
        eff = raw_tm * size_factor * acc_factor
        t_val = eff - 25.0
        if tier_label == "UNRANKED":
            if t_val < 180:
                tier_label = "APEX INHUMAN"
            elif t_val < 205:
                tier_label = "NEURAL APEX (GM)"
            elif t_val < 230:
                tier_label = "SUBMILLI ELITE"
            elif t_val < 255:
                tier_label = "DIAMOND REACTION"
            elif t_val < 285:
                tier_label = "PLATINUM REACTION"
            elif t_val < 315:
                tier_label = "GOLD REACTION"
            elif t_val < 360:
                tier_label = "SILVER / STANDARD"
            else:
                tier_label = "BRONZE / ENTRY"
        return round(eff, 2), tier_label

    # mode == "ace"
    mm = target_mm if target_mm is not None else 25.0
    size_factor = 0.96 if mm <= 12 else (1.04 if mm >= 50 else 1.0)
    adj = raw_tm * size_factor
    if tier_label == "UNRANKED":
        if adj < 180:
            tier_label = "APEX INHUMAN"
        elif adj < 205:
            tier_label = "NEURAL APEX (GM)"
        elif adj < 230:
            tier_label = "SUBMILLI ELITE"
        elif adj < 255:
            tier_label = "DIAMOND REACTION"
        elif adj < 285:
            tier_label = "PLATINUM REACTION"
        elif adj < 315:
            tier_label = "GOLD REACTION"
        elif adj < 360:
            tier_label = "SILVER / STANDARD"
        else:
            tier_label = "BRONZE / ENTRY"
    return round(adj, 2), tier_label


def parse_packet_and_csv(packet_text: str, csv_text: str) -> dict:
    kv = {}
    for line in (packet_text or "").splitlines():
        if "=" in line and not line.startswith("---"):
            k, v = line.split("=", 1)
            kv[k.strip()] = v.strip()

    meta = {}
    for line in (csv_text or "").splitlines():
        s = line.strip()
        if s.startswith("#"):
            m = re.match(r"^#\s*([^:]+):\s*(.+)$", s)
            if m:
                meta[m.group(1).strip()] = m.group(2).strip()
            elif "SHA256=" in s:
                meta["SHA256_LINE"] = s.split("SHA256=", 1)[1].strip()

    def num_from_text(pattern: str, text: str):
        m = re.search(pattern, text, re.IGNORECASE)
        if not m:
            return None
        try:
            return float(m.group(1))
        except ValueError:
            return None

    combined = f"{packet_text}\n" + "\n".join(f"{k}: {v}" for k, v in meta.items())
    rows = _extract_csv_rows(csv_text)
    rts = [float(r["rt"]) for r in rows if r["rt"] is not None and not r["is_foul"]]

    mode_hint = (
        kv.get("MODE")
        or kv.get("DIVISION")
        or meta.get("Division")
        or combined
    ).lower()
    if "ace" in mode_hint or "split_ms" in (csv_text or "").lower():
        mode = "ace"
    elif "kinetic" in mode_hint or "velocity" in mode_hint:
        mode = "kinetic"
    elif "dynamic" in mode_hint or "delta_px" in (csv_text or "").lower():
        mode = "dynamic"
    else:
        mode = "static"

    player_pipe_handle = ""
    for v in meta.values():
        if "Player:" in v:
            m_p = re.search(r"Player:\s*([^|\r\n]+)", v)
            if m_p:
                player_pipe_handle = m_p.group(1).strip()
                break

    handle = (
        kv.get("HANDLE")
        or meta.get("Player")
        or meta.get("Player Handle")
        or player_pipe_handle
        or "00TWITCHY"
    ).strip().upper()
    steam_id = (kv.get("STEAM_ID") or meta.get("Steam ID") or RWR_STEAM_ID).strip()
    audit_hash = (kv.get("AUDIT_HASH") or meta.get("Audit Hash") or "").strip()
    sha256 = (meta.get("SHA256_LINE") or kv.get("SHA256") or "").strip()

    trimmed_mean = num_from_text(r"Trimmed\s*Mean[:\s]+([0-9]+(?:\.[0-9]+)?)", combined)
    if trimmed_mean is None and rts:
        s_rts = sorted(rts)
        if mode == "static":
            trimmed_set = s_rts[1:-1] if len(s_rts) >= 10 else s_rts
        elif mode == "ace":
            trim = max(1, int(len(s_rts) * 0.1)) if len(s_rts) >= 5 else 0
            trimmed_set = s_rts[trim:len(s_rts) - trim] if trim else s_rts
        else:
            trimmed_set = s_rts[1:-1] if len(s_rts) >= 5 else s_rts
        trimmed_mean = round(sum(trimmed_set) / len(trimmed_set), 2)

    fastest_hit = num_from_text(r"(?:Fastest\s*Hit|Fastest\s*Split)[:\s]+([0-9]+(?:\.[0-9]+)?)", combined)
    if fastest_hit is None and rts:
        fastest_hit = min(rts)

    fouls_val = num_from_text(r"\bFouls[:\s]+([0-9]+)", combined)
    fouls_from_rows = sum(1 for r in rows if r["is_foul"] or (r["rt"] is not None and r["rt"] < 100.0 and mode == "static"))
    fouls = int(fouls_val) if fouls_val is not None else fouls_from_rows

    misses_val = num_from_text(r"\bMisses[:\s]+([0-9]+)", combined)
    misses_from_rows = sum(1 for r in rows if r["is_miss"] or r["hit"] is False)
    misses = int(misses_val) if misses_val is not None else misses_from_rows

    hits_val = num_from_text(r"\bHits[:\s]+([0-9]+)", combined)
    hits_from_rows = sum(1 for r in rows if r["hit"] is True) or len(rts)
    hits = int(hits_val) if hits_val is not None else hits_from_rows

    trials_req = num_from_text(r"Trials\s*Requested[:\s]+([0-9]+)", combined)
    trials_comp = num_from_text(r"Trials\s*Completed[:\s]+([0-9]+)", combined)
    trials_int = int(trials_comp or trials_req or len(rows) or len(rts) or 10)

    target_mm = num_from_text(r"Target\s*Size[:\s]+([0-9]+(?:\.[0-9]+)?)\s*mm", combined)
    board_span_match = re.search(r"Board\s*Span[:\s]+([A-Za-z0-9_-]+)", combined, re.IGNORECASE)
    board_span = (board_span_match.group(1).lower() if board_span_match else "micro")
    cue_match = re.search(r"Spawn\s*Cue[:\s]+([A-Za-z0-9_-]+)", combined, re.IGNORECASE)
    cue_token = (cue_match.group(1).lower() if cue_match else "spawn_tone")

    if mode == "static":
        raw_div = (
            kv.get("DIVISION")
            or meta.get("Division")
            or (f"static_visual_{trials_int}" if "visual" in cue_token or "pure_visual" in cue_token else f"static_tone")
        )
    elif mode == "dynamic":
        mm_int = int(round(target_mm)) if target_mm is not None else 25
        span_norm = "medium" if board_span in ("med", "medium") else ("full" if board_span == "full" else "micro")
        raw_div = kv.get("DIVISION") or f"dynamic_{span_norm}_{mm_int}mm"
    elif mode == "kinetic":
        raw_div = kv.get("DIVISION") or "kinetic"
    else:
        raw_div = "ace"

    division = _normalize_worker_division(raw_div, fallback="static_visual")

    adj_score_ms, tier_label = _resolve_mode_score_and_rank(
        mode=mode,
        raw_tm=trimmed_mean,
        best_ms=fastest_hit,
        hits=hits,
        fouls=fouls,
        misses=misses,
        total_trials=trials_int,
        target_mm=target_mm,
        board_span=board_span,
        spawn_cue=cue_token,
        meta_tier=meta.get("Rank Tier", ""),
    )

    clip_size_mb = (
        num_from_text(r"OBS_CLIP_SIZE_MB[:\s]+([0-9]+(?:\.[0-9]+)?)", combined)
        or num_from_text(r"\(([0-9]+(?:\.[0-9]+)?)\s*MB\)", combined)
    )
    over_800mb = bool(clip_size_mb is not None and clip_size_mb > 800.0)


    clip_raw = kv.get("OBS_SOURCE_CLIP") or kv.get("OBS_BUNDLE_CLIP") or ""
    clip_name = Path(clip_raw).name if clip_raw else ""
    if not clip_name:
        m_clip = re.search(
            r"([0-9]{4}-[0-9]{2}-[0-9]{2}[ T][0-9]{2}-[0-9]{2}-[0-9]{2}\.(?:mp4|mkv|mov))",
            combined,
            re.IGNORECASE,
        )
        if m_clip:
            clip_name = m_clip.group(1)

    video_proof_url = (kv.get("VIDEO_PROOF_URL") or "").strip() or None

    sub_150_count = sum(1 for x in rts if x < 150.0)
    sub_150_pct = round((sub_150_count / len(rts)) * 100.0, 2) if rts else 0.0

    flags = []
    if not audit_hash:
        flags.append("Missing Audit Hash")
    if not sha256:
        flags.append("Missing SHA256")
    if fouls > 0:
        flags.append(f"Fouls recorded: {fouls}")
    if rts and len(rts) != trials_int and mode != "ace":
        flags.append(f"Trial row mismatch: parsed {len(rts)} vs expected {trials_int}")
    if over_800mb:
        flags.append(f"Clip over 800 MB ({clip_size_mb} MB) - keep/host via bundle folder")
        

    verdict = "FLAGGED" if flags else "PASS"

    return {
        "verdict": verdict,
        "flags": flags,
        "sub_150_count": sub_150_count,
        "trials_parsed": len(rts),
        "sub_150_pct": sub_150_pct,
        "payload": {
            "steamId": steam_id,
            "callsign": handle,
            "division": division,
            "bestMs": fastest_hit,
            "trimmedMeanMs": adj_score_ms if adj_score_ms is not None else trimmed_mean,
            "rawTrimmedMeanMs": trimmed_mean,
            "hits": hits,
            "totalTrials": trials_int,
            "fouls": fouls,
            "tierLabel": tier_label,
            "auditHash": audit_hash,
            "videoProofUrl": video_proof_url,
            "splits": [round(x, 2) for x in rts],
            "sha256": sha256,
            "clip_name": clip_name,
            "clip_size_mb": clip_size_mb,
            "over_800mb": over_800mb,
        },
    }


def post_score_to_worker(payload: dict) -> dict:
    url = f"{WORKER_BASE_URL}{WORKER_SUBMIT_PATH}"
    worker_body = {
        "steamId": payload.get("steamId") or RWR_STEAM_ID,
        "callsign": payload.get("callsign"),
        "division": payload.get("division"),
        "bestMs": payload.get("bestMs"),
        "trimmedMeanMs": payload.get("trimmedMeanMs"),
        "hits": payload.get("hits"),
        "totalTrials": payload.get("totalTrials"),
        "fouls": int(payload.get("fouls") or 0),
        "tierLabel": payload.get("tierLabel"),
        "auditHash": payload.get("auditHash"),
        "videoProofUrl": payload.get("videoProofUrl"),
        "splits": payload.get("splits") or [],
    }
    video_proof_url = payload.get("videoProofUrl")
    if not video_proof_url and (
        payload.get("multiCamActive")
        or str(payload.get("clip_name") or "").lower().endswith(".mp4")
    ):
        video_proof_url = payload.get("jumpUrl") or "attached-mp4"
    worker_body["videoProofUrl"] = video_proof_url
    body = json.dumps(worker_body).encode("utf-8")
    headers = {
        "Content-Type": "application/json",
        "Accept": "application/json",
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) SubMilliBot/1.0",
    }
    if WORKER_API_KEY:
        headers["Authorization"] = f"Bearer {WORKER_API_KEY}"

    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            return {"ok": True, "status": resp.status, "response": raw[:300]}
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:250]
        return {"ok": False, "status": exc.code, "error": f"HTTP {exc.code}: {detail}"}
    except Exception as exc:
        return {"ok": False, "status": None, "error": str(exc)}


# ---------------------------------------------------------
# URL PARSING HELPERS
# ---------------------------------------------------------
URL_REGEX = re.compile(r'https?://[^\s<>"]+|www\.[^\s<>"]+')


def extract_urls(text: str) -> list[str]:
    return URL_REGEX.findall(text)


def is_google_drive_url(url: str) -> bool:
    return "drive.google.com" in url

def normalize_channel_slug(channel) -> str:
    raw = (getattr(channel, "name", "") or "").strip().lower()
    if "·" in raw:
        raw = raw.split("·", 1)[1].strip()
    return raw


def _ask_coach_gemini_sync(question: str) -> str:
    resp = client.models.generate_content(
        model="gemini-2.5-flash",
        contents=question,
        config={"system_instruction": COACH_SYSTEM_PROMPT},
    )
    return (getattr(resp, "text", None) or "Couldn't generate a coaching reply right now.").strip()


# ---------------------------------------------------------
# DISCORD EVENT HANDLERS & JUDGE COMMANDS
# ---------------------------------------------------------
@bot.event
async def on_ready():
    print(f"Logged in as {bot.user.name} ({bot.user.id})")
    print(f"{RWR_BOT_LABEL} active | judge_channel={JUDGE_CHANNEL_NAME} (id={JUDGE_CHANNEL_ID}) | public/private guild channel enabled.")


@bot.event
async def on_message(message: discord.Message):
    if message.author.bot:
        return

    ch_id = getattr(message.channel, "id", None)
    ch_name = getattr(message.channel, "name", "unknown")
    att_names = [a.filename for a in message.attachments]
    print(f"[MSG] channel={ch_name} ({ch_id}) author={message.author} attachments={att_names}")

    # 1. Dedicated #rwr-judge-jury packet/CSV verifier & reactionworldrecords.com publisher
    if is_judge_jury_channel(message.channel):
        print(f"[JUDGE] Matched judge channel ({ch_id}) | AUTO_PUBLISH={AUTO_PUBLISH}")
        try:
            packet_text = ""
            csv_text = ""
            for att in message.attachments:
                fname = att.filename.lower()
                if fname.endswith(".csv"):
                    csv_text = (await att.read()).decode("utf-8", errors="replace")
                elif fname.endswith(".txt") or fname.endswith(".log"):
                    packet_text = (await att.read()).decode("utf-8", errors="replace")

            if message.content and message.content.strip():
                content = message.content.strip()
                if "trial_index,rt_ms" in content and not csv_text:
                    csv_text = content
                if not packet_text:
                    packet_text = content

            print(f"[JUDGE] Loaded packet_chars={len(packet_text)} csv_chars={len(csv_text)}")
            if packet_text or csv_text:
                parsed = parse_packet_and_csv(packet_text, csv_text)
                p = parsed["payload"]
                sync_status = "Skipped (RWR_AUTO_PUBLISH=false)"
                if AUTO_PUBLISH and parsed["verdict"] == "PASS":
                    res = await asyncio.to_thread(post_score_to_worker, p)
                    sync_status = (
                        f"Posted ({res['status']}) to {WORKER_BASE_URL}{WORKER_SUBMIT_PATH}"
                        if res["ok"]
                        else f"Failed: {res['error']}"
                    )

                embed = discord.Embed(
                    title=f"RWR Judge & Jury Audit: {parsed['verdict']}",
                    color=discord.Color.green() if parsed["verdict"] == "PASS" else discord.Color.orange(),
                )
                embed.add_field(name="Callsign", value=p["callsign"], inline=True)
                embed.add_field(name="Division", value=p["division"], inline=True)
                embed.add_field(
                    name="Trimmed Mean",
                    value=f"{p['trimmedMeanMs']} ms" if p.get("trimmedMeanMs") is not None else "--",
                    inline=True,
                )
                embed.add_field(
                    name="Fastest Hit",
                    value=f"{p['bestMs']} ms" if p.get("bestMs") is not None else "--",
                    inline=True,
                )
                embed.add_field(
                    name="Sub-150ms Trials",
                    value=f"{parsed['sub_150_count']}/{parsed['trials_parsed']} ({parsed['sub_150_pct']}%)"
                    if parsed["trials_parsed"]
                    else "--",
                    inline=True,
                )
                embed.add_field(name="Fouls", value=str(p["fouls"]), inline=True)
                embed.add_field(
                    name="OBS Clip",
                    value=f"{p['clip_name'] or 'None'} ({p['clip_size_mb'] or '--'} MB)",
                    inline=False,
                )
                embed.add_field(name="Audit Hash", value=p.get("audit_hash") or p.get("auditHash") or p.get("AUDIT_HASH") or "--", inline=False)
                embed.add_field(name="Flags", value=", ".join(parsed["flags"]) if parsed["flags"] else "None", inline=False)
                embed.add_field(name="Registry Sync", value=sync_status, inline=False)

                await message.channel.send(
                    content=f"```json\n{json.dumps(p, indent=2)}\n```",
                    embed=embed,
                )
                print(f"[JUDGE] Audit posted for {p['callsign']} ({parsed['verdict']})")
            else:
                print("[JUDGE] No packet/CSV text or matching attachment found in message.")
        except Exception as exc:
            print(f"[JUDGE ERROR] {type(exc).__name__}: {exc}")

        await bot.process_commands(message)
        return

    norm_ch = normalize_channel_slug(message.channel)

    # Keep feed-only and webhook ops rooms quiet from chat/packet replies
    if norm_ch in FEED_ONLY_CHANNELS or norm_ch == WEBHOOK_OPS_CHANNEL_NAME:
        await bot.process_commands(message)
        return

    # Route Ranked Judge & Jury packets into packet parser + Cloudflare Worker sync
    if norm_ch == RANK_JUDGE_CHANNEL_NAME:
        print(f"[RANK-JUDGE] Matched ranked judge channel ({ch_id}) | AUTO_PUBLISH={AUTO_PUBLISH}")
        try:
            packet_text = ""
            csv_text = ""
            for att in message.attachments:
                fname = att.filename.lower()
                if fname.endswith(".csv"):
                    csv_text = (await att.read()).decode("utf-8", errors="replace")
                elif fname.endswith(".txt") or fname.endswith(".log"):
                    packet_text = (await att.read()).decode("utf-8", errors="replace")

            if message.content and message.content.strip():
                content = message.content.strip()
                if "trial_index,rt_ms" in content and not csv_text:
                    csv_text = content
                if not packet_text:
                    packet_text = content

            if packet_text or csv_text:
                parsed = parse_packet_and_csv(packet_text, csv_text)
                p = dict(parsed["payload"])
                if not p.get("division") or str(p.get("division")).lower() in {"static", "rwr"}:
                    p["division"] = "ranked"

                sync_status = "Skipped (RWR_AUTO_PUBLISH=false)"
                if AUTO_PUBLISH and parsed["verdict"] == "PASS":
                    res = await asyncio.to_thread(post_score_to_worker, p)
                    sync_status = (
                        f"Posted ({res['status']}) to {WORKER_BASE_URL}{WORKER_SUBMIT_PATH}"
                        if res["ok"]
                        else f"Failed: {res['error']}"
                    )

                embed = discord.Embed(
                    title=f"Ranked Judge & Jury Audit: {parsed['verdict']}",
                    color=discord.Color.green() if parsed["verdict"] == "PASS" else discord.Color.orange(),
                )
                embed.add_field(name="Callsign", value=p["callsign"], inline=True)
                embed.add_field(name="Division", value=p["division"], inline=True)
                embed.add_field(
                    name="Trimmed Mean",
                    value=f"{p['trimmedMeanMs']} ms" if p.get("trimmedMeanMs") is not None else "--",
                    inline=True,
                )
                embed.add_field(
                    name="Fastest Hit",
                    value=f"{p['bestMs']} ms" if p.get("bestMs") is not None else "--",
                    inline=True,
                )
                embed.add_field(
                    name="Sub-150ms Trials",
                    value=f"{parsed['sub_150_count']}/{parsed['trials_parsed']} ({parsed['sub_150_pct']}%)"
                    if parsed["trials_parsed"]
                    else "--",
                    inline=True,
                )
                embed.add_field(name="Fouls", value=str(p["fouls"]), inline=True)
                embed.add_field(
                    name="Audit Hash",
                    value=p.get("audit_hash") or p.get("auditHash") or p.get("AUDIT_HASH") or "--",
                    inline=False,
                )
                embed.add_field(name="Flags", value=", ".join(parsed["flags"]) if parsed["flags"] else "None", inline=False)
                embed.add_field(name="Registry Sync", value=sync_status, inline=False)

                await message.channel.send(
                    content=f"```json\n{json.dumps(p, indent=2)}\n```",
                    embed=embed,
                )
        except Exception as exc:
            print(f"[RANK-JUDGE ERROR] {type(exc).__name__}: {exc}")

        await bot.process_commands(message)
        return

    # Answer BYOK & rules/coaching questions in #🥼 · byok-coach_gemini
    if norm_ch == COACH_CHANNEL_NAME:
        question = (message.content or "").strip()
        if question:
            try:
                async with message.channel.typing():
                    answer = await asyncio.to_thread(_ask_coach_gemini_sync, question)
                await message.reply(answer[:1950], mention_author=False)
            except Exception as exc:
                print(f"[COACH ERROR] {type(exc).__name__}: {exc}")
        await bot.process_commands(message)
        return

    # 2. Multi-forum & thread pipeline (Forensics, Mechanics, Aim Coach, Reaction Coach & Ranked)
    channel_name = ""
    thread_tags = []
    if isinstance(message.channel, discord.Thread):
        parent_channel = message.channel.parent
        if parent_channel:
            channel_name = parent_channel.name.lower()
        if hasattr(message.channel, "applied_tags") and message.channel.applied_tags:
            thread_tags = [tag.name.lower() for tag in message.channel.applied_tags]
    else:
        channel_name = (getattr(message.channel, "name", "") or "").lower()

    active_prompt = None
    audit_label = ""
    is_ranked_run = False

    if RANKED_FORUM_KEYWORD in channel_name:
        active_prompt = BENCHMARK_PROMPT
        audit_label = "SubMilliRT Ranked Benchmark Audit"
        is_ranked_run = True
    elif FORENSIC_FORUM_KEYWORD in channel_name:
        active_prompt = FORENSIC_PROMPT
        audit_label = "Forensic Telemetry Audit"
    elif any("reaction" in t for t in thread_tags):
        active_prompt = REACTION_COACH_PROMPT
        audit_label = "Visual Reaction & Biomechanical Coaching"
    elif AIM_FORUM_KEYWORD in channel_name or any("aim" in t or "kovaak" in t for t in thread_tags):
        active_prompt = AIM_COACH_PROMPT
        audit_label = "Aim Training Replay Analysis"
    elif COACHING_FORUM_KEYWORD in channel_name:
        active_prompt = COACHING_PROMPT
        audit_label = "Biomechanical & Tactical Review"

    if not active_prompt:
        await bot.process_commands(message)
        return

    video_attachment = None
    csv_attachment = None

    for att in message.attachments:
        if att.filename.endswith(".csv"):
            csv_attachment = att
        elif att.content_type and "video" in att.content_type:
            video_attachment = att
        elif att.filename.endswith((".mp4", ".mov", ".mkv", ".webm")):
            video_attachment = att

    urls = extract_urls(message.content)

    if not video_attachment and not urls and not csv_attachment:
        await bot.process_commands(message)
        return

    qualifying_role = None
    trimmed_mean = 0.0
    telemetry_summary = ""

    if is_ranked_run:
        if not csv_attachment:
            await message.reply("SubMilliRT Ranked: Please attach your session `.csv` export file.")
            return

        csv_bytes = await csv_attachment.read()
        csv_text = csv_bytes.decode("utf-8", errors="ignore")
        qualifying_role, trimmed_mean, telemetry_summary = calculate_submillirt_tier(csv_text)

        if not qualifying_role:
            await message.reply(telemetry_summary)
            return

        parsed_rts = extract_trial_values_from_csv(csv_text)
        target_trial_block = len(parsed_rts)

        pre_check = evaluate_static_50mm_pre_verification(
            trials=parsed_rts,
            target_trials=target_trial_block,
            has_video_proof=bool(video_attachment or urls),
            trimmed_mean_ms=trimmed_mean,
        )

        await asyncio.to_thread(
            stage_run_to_review_webhook,
            pre_check,
            player_label=str(message.author),
            tier_label=qualifying_role,
            source_channel=getattr(message.channel, "name", "dm"),
            proof_summary=urls[0] if urls else ("Video attached" if video_attachment else "CSV only"),
        )

        if not video_attachment and not urls:
            if trimmed_mean < 140.0:
                await message.reply(
                    f"{telemetry_summary}\n"
                    "Podium / Sub-140ms Tier Detected: To claim this role, please submit your uncut video/handcam alongside this CSV!"
                )
                return

            guild = message.guild
            member = guild.get_member(message.author.id) if guild else None
            role_msg = ""
            if member:
                role = discord.utils.get(guild.roles, name=qualifying_role)
                if role:
                    try:
                        await member.add_roles(role)
                        role_msg = f"\n**RANK GRANTED:** Successfully assigned {role.mention} to {member.mention}!"
                    except discord.Forbidden:
                        role_msg = f"\nPermissions Warning: Place SubMilliBot higher than `{qualifying_role}` in Server Settings to assign roles."
                else:
                    role_msg = f"\nRole `{qualifying_role}` not found on server."

            await message.reply(f"### SubMilliRT Official Ranked Benchmark\n{telemetry_summary}{role_msg}")
            return

    status_msg = await message.reply(f"SubMilliBot: Initializing {audit_label}... Downloading media.")
    print(f"[*] Processing submission in '{channel_name}' from {message.author.name} (Pipeline: {audit_label})...")

    temp_filename = f"temp_{message.id}.mp4"
    uploaded_gemini_file = None

    try:
        if video_attachment:
            await video_attachment.save(temp_filename)
        elif urls:
            target_url = urls[0]
            if is_google_drive_url(target_url):
                print(f"[*] Downloading Google Drive file: {target_url}")
                await asyncio.to_thread(gdown.download, target_url, temp_filename, quiet=False, fuzzy=True)
            else:
                print(f"[*] Downloading video stream via yt-dlp: {target_url}")
                proc = await asyncio.create_subprocess_exec(
                    sys.executable, "-m", "yt_dlp", "-f", "mp4/best[ext=mp4]/best", "-o", temp_filename, target_url,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                _, _ = await proc.communicate()
                if proc.returncode != 0:
                    raise RuntimeError("Unable to retrieve remote video stream. Please upload an .mp4 directly or via Google Drive.")

        if not os.path.exists(temp_filename) or os.path.getsize(temp_filename) == 0:
            raise FileNotFoundError("Video download failed or file is empty.")

        await status_msg.edit(content="SubMilliBot: Uploading telemetry to Gemini 3.1 Pro...")
        uploaded_gemini_file = await asyncio.to_thread(
            client.files.upload,
            file=temp_filename,
        )

        await status_msg.edit(content="SubMilliBot: Ingesting multimodal frames...")
        while uploaded_gemini_file.state.name == "PROCESSING":
            await asyncio.sleep(5)
            uploaded_gemini_file = await asyncio.to_thread(
                client.files.get,
                name=uploaded_gemini_file.name,
            )

        if uploaded_gemini_file.state.name == "FAILED":
            raise RuntimeError("Gemini failed to process the video frames.")

        await status_msg.edit(content=f"SubMilliBot: Running {audit_label} via Gemini 3.1 Pro...")
        response = await asyncio.to_thread(
            client.models.generate_content,
            model="gemini-3.1-pro-preview",
            contents=[uploaded_gemini_file, active_prompt],
        )

        report_text = response.text or ""
        header = f"### SubMilliBot - {audit_label}\n"

        if is_ranked_run and telemetry_summary:
            header += f"\n{telemetry_summary}\n---\n"

        if is_ranked_run and qualifying_role and "[VERIFIED OFFICIAL]" in report_text:
            guild = message.guild
            member = guild.get_member(message.author.id) if guild else None
            if member:
                role = discord.utils.get(guild.roles, name=qualifying_role)
                if role:
                    try:
                        await member.add_roles(role)
                        header += f"**RANK GRANTED:** Successfully assigned {role.mention} to {member.mention}!\n\n"
                    except discord.Forbidden:
                        header += f"Permissions Warning: Place SubMilliBot higher than `{qualifying_role}` to assign roles.\n\n"

        if isinstance(message.channel, discord.Thread) and message.channel.parent:
            thread = message.channel
            parent_forum = thread.parent

            if hasattr(parent_forum, "available_tags"):
                verified_tag = next((t for t in parent_forum.available_tags if "verified" in t.name.lower()), None)
                flagged_tag = next((t for t in parent_forum.available_tags if "flagged" in t.name.lower() or "review" in t.name.lower()), None)

                new_tags = [t for t in thread.applied_tags if "pending" not in t.name.lower()]

                if "[VERIFIED OFFICIAL]" in report_text and verified_tag:
                    if verified_tag not in new_tags:
                        new_tags.append(verified_tag)
                elif "[FLAGGED FOR REVIEW]" in report_text and flagged_tag:
                    if flagged_tag not in new_tags:
                        new_tags.append(flagged_tag)

                try:
                    await thread.edit(applied_tags=new_tags[:5])
                except Exception as tag_err:
                    print(f"[!] Could not update thread tags: {tag_err}")

        full_output = header + report_text
        chunks = [full_output[i:i + 1900] for i in range(0, len(full_output), 1900)]
        await status_msg.edit(content=chunks[0])
        for chunk in chunks[1:]:
            await message.channel.send(chunk)

    except Exception as e:
        print(f"[!] Pipeline error: {e}")
        await status_msg.edit(content=f"Error executing telemetry analysis: `{str(e)}`")

    finally:
        if os.path.exists(temp_filename):
            try:
                os.remove(temp_filename)
            except OSError:
                pass

        if uploaded_gemini_file:
            try:
                await asyncio.to_thread(client.files.delete, name=uploaded_gemini_file.name)
            except Exception:
                pass

    await bot.process_commands(message)


def register_pending_rwr_run(
    pre_verification: dict,
    player_label: str,
    tier_label: Optional[str] = None,
    source_channel: Optional[str] = None,
    proof_summary: Optional[str] = None,
) -> str:
    run_id = f"rwr-{uuid.uuid4().hex[:6]}"
    PENDING_RWR_RUNS[run_id] = {
        "run_id": run_id,
        "status": "PENDING_RWR",
        "pre_verification": pre_verification,
        "player_label": player_label or "Unknown",
        "tier_label": tier_label or "Unassigned",
        "source_channel": source_channel or "Discord / In-Game",
        "proof_summary": proof_summary or "None provided",
        "created_at": int(time.time()),
    }
    return run_id


def _is_rwr_judge(member: discord.abc.User) -> bool:
    if isinstance(member, discord.Member):
        if member.guild_permissions.administrator or member.guild_permissions.manage_guild:
            return True
        return any(role.name == RWR_JUDGE_ROLE_NAME for role in member.roles)
    return False


@bot.command(name="rwr_pending")
async def rwr_pending_cmd(ctx: commands.Context):
    if not _is_rwr_judge(ctx.author):
        await ctx.reply("Judge & Jury permissions required.")
        return

    if not PENDING_RWR_RUNS:
        await ctx.reply("No runs currently waiting in the RWR queue.")
        return

    lines = [
        f"`{rid}` | **{item['player_label']}** | {item['tier_label']} | {item['pre_verification'].get('trimmed_mean_ms', 'N/A')} ms | {item['pre_verification'].get('status')}"
        for rid, item in list(PENDING_RWR_RUNS.items())[-10:]
    ]
    await ctx.reply("**Pending RWR Runs:**\n" + "\n".join(lines))


def _write_verified_rwr_leaderboard(record: dict) -> tuple[bool, str]:
    sanitized_entry = {
        "run_id": record["run_id"],
        "status": "VERIFIED",
        "player_label": record["player_label"],
        "tier_label": record["tier_label"],
        "trimmed_mean_ms": record["pre_verification"].get("trimmed_mean_ms"),
        "target_trials": record["pre_verification"].get("target_trials"),
        "approved_by": record.get("approved_by"),
        "approved_at": record.get("approved_at"),
    }
    VERIFIED_RWR_RUNS[record["run_id"]] = sanitized_entry
    return True, "Leaderboard updated & raw staging data wiped."


@bot.command(name="rwr_approve")
async def rwr_approve_cmd(ctx: commands.Context, run_id: str):
    if not _is_rwr_judge(ctx.author):
        await ctx.reply("Judge & Jury permissions required.")
        return

    record = PENDING_RWR_RUNS.pop(run_id, None)
    if not record:
        await ctx.reply(f"Run `{run_id}` was not found in pending RWR runs.")
        return

    record["status"] = "VERIFIED"
    record["approved_by"] = str(ctx.author)
    record["approved_at"] = int(time.time())
    VERIFIED_RWR_RUNS[run_id] = record

    record.pop("raw_trials", None)
    record.pop("csv_text", None)
    _write_verified_rwr_leaderboard(record)

    await ctx.reply(
        f"**VERIFIED (`{run_id}`)** for **{record['player_label']}** ({record['tier_label']}, {record['pre_verification'].get('trimmed_mean_ms', 'N/A')} ms) by {ctx.author.mention}."
    )


@bot.command(name="rwr_reject")
async def rwr_reject_cmd(ctx: commands.Context, run_id: str, *, reason: str = "Rejected by Judge & Jury"):
    if not _is_rwr_judge(ctx.author):
        await ctx.reply("Judge & Jury permissions required.")
        return

    record = PENDING_RWR_RUNS.pop(run_id, None)
    if not record:
        await ctx.reply(f"Run `{run_id}` was not found in pending RWR runs.")
        return

    await ctx.reply(
        f"**REJECTED (`{run_id}`)** for **{record['player_label']}** - Reason: {reason}"
    )


if __name__ == "__main__":
    bot.run(DISCORD_TOKEN)
