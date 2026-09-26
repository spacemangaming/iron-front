"""Procedural Vehicle Audio Synthesizer for Iron Front.

Synthesizes high-fidelity, physically-modeled, seamlessly loopable audio files
for realistic vehicles (MBTs, Turbines, Helicopters, Jets, Boats, Drones, SCIFI).
All files are saved as 16-bit 44.1kHz Stereo PCM WAV into sounds/.
"""
from __future__ import annotations

import math
from pathlib import Path
import wave
import numpy as np

REPO_ROOT = Path(__file__).resolve().parents[1]
SOUNDS_DIR = REPO_ROOT / "sounds"
SAMPLE_RATE = 44100


def make_seamless_loop(signal: np.ndarray, crossfade_sec: float = 0.15) -> np.ndarray:
    """Equal-power crossfade of the tail into the head to ensure 100% pop-free looping."""
    fade_len = int(SAMPLE_RATE * crossfade_sec)
    if fade_len >= len(signal) // 2:
        fade_len = len(signal) // 4

    t = np.linspace(0, 1, fade_len)
    fade_in = np.sin(t * (np.pi / 2))
    fade_out = np.cos(t * (np.pi / 2))

    tail = signal[-fade_len:].copy()
    head = signal[:fade_len].copy()

    signal[:fade_len] = head * fade_in + tail * fade_out
    return signal[:-fade_len]


def write_wav_file(path: Path, left: np.ndarray, right: np.ndarray) -> None:
    """Save 2-channel audio as 16-bit PCM WAV."""
    # Peak normalization to -1.0 dB
    max_val = max(np.max(np.abs(left)), np.max(np.abs(right)), 1e-6)
    target_peak = 0.89  # -1 dB
    left = (left / max_val) * target_peak
    right = (right / max_val) * target_peak

    left_pcm = (np.clip(left, -1.0, 1.0) * 32767).astype(np.int16)
    right_pcm = (np.clip(right, -1.0, 1.0) * 32767).astype(np.int16)

    # Interleave
    stereo = np.empty((len(left_pcm) * 2,), dtype=np.int16)
    stereo[0::2] = left_pcm
    stereo[1::2] = right_pcm

    with wave.open(str(path), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SAMPLE_RATE)
        wf.writeframes(stereo.tobytes())


def generate_colored_noise(samples: int, color: str = "pink") -> np.ndarray:
    """Generate shaped noise (pink, brown, or white)."""
    white = np.random.normal(0, 1, samples)
    if color == "white":
        return white
    
    # FFT filtering for 1/f or 1/f^2
    fft_spec = np.fft.rfft(white)
    freqs = np.fft.rfftfreq(samples, 1.0 / SAMPLE_RATE)
    freqs[0] = 1.0  # avoid division by zero
    
    if color == "pink":
        factor = 1.0 / np.sqrt(freqs)
    elif color == "brown":
        factor = 1.0 / freqs
    else:
        factor = np.ones_like(freqs)
        
    filtered = np.fft.irfft(fft_spec * factor, n=samples)
    filtered -= np.mean(filtered)
    std = np.std(filtered)
    return filtered / (std if std > 1e-6 else 1.0)


# ============================================================================
# SYNTHESIS ENGINES
# ============================================================================

def synth_diesel_engine(
    duration: float = 3.5,
    rpm: float = 850.0,
    cylinders: int = 8,
    turbo_freq: float = 2200.0,
    turbo_mix: float = 0.2,
    chatter: float = 0.25,
    deep_rumble: float = 0.4,
) -> tuple[np.ndarray, np.ndarray]:
    """Physically modeled diesel engine with cylinder firing, turbo whine, and clatter."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    # 4-stroke engine: 2 revolutions per cylinder fire cycle
    stroke_freq = (rpm / 60.0) * (cylinders / 2.0)
    
    # Fundamental and rich harmonic series (odd harmonics prominent for diesel)
    signal = np.zeros(total_samples)
    for h in range(1, 18):
        harmonic_freq = stroke_freq * h
        if harmonic_freq > SAMPLE_RATE / 2:
            break
        # Diesel signature: strong 1st, 3rd, 4th, 6th harmonics
        amp = (1.0 / (h ** 0.65)) * (1.3 if h % 2 == 1 else 0.8)
        # Subtle phase wander
        phase_jitter = 0.05 * np.sin(2 * np.pi * 0.7 * t + h)
        signal += amp * np.sin(2 * np.pi * harmonic_freq * t + phase_jitter)

    # Non-linear cylinder compression waveshaping (tanh saturation)
    signal = np.tanh(signal * 1.8)

    # Combustion chamber low-frequency rumble
    brown_noise = generate_colored_noise(total_samples, "brown")
    combustion_mod = 0.5 * (1.0 + np.sin(2 * np.pi * stroke_freq * t))
    signal += deep_rumble * brown_noise * combustion_mod

    # Mechanical clatter (valve train / injector ticking)
    if chatter > 0:
        clatter_pulses = np.abs(np.sin(2 * np.pi * stroke_freq * t)) ** 24
        clatter_noise = generate_colored_noise(total_samples, "pink")
        signal += chatter * clatter_pulses * clatter_noise

    # Turbocharger compressor spool whine
    if turbo_mix > 0:
        turbo_jitter = 1.0 + 0.02 * np.sin(2 * np.pi * 1.2 * t)
        turbo_tone = np.sin(2 * np.pi * turbo_freq * turbo_jitter * t)
        turbo_tone += 0.4 * np.sin(2 * np.pi * (turbo_freq * 2.0) * turbo_jitter * t)
        turbo_hiss = generate_colored_noise(total_samples, "pink") * 0.15
        signal += turbo_mix * (turbo_tone + turbo_hiss)

    # Stereo imaging with slight micro-delay
    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.003)) + 0.1 * generate_colored_noise(total_samples, "pink")

    left_loop = make_seamless_loop(left)
    right_loop = make_seamless_loop(right)
    return left_loop, right_loop


def synth_gas_turbine(
    duration: float = 3.5,
    spool_freq: float = 1450.0,
    drone_freq: float = 85.0,
    exhaust_roar: float = 0.6,
    sub_bass: float = 0.5,
) -> tuple[np.ndarray, np.ndarray]:
    """Gas turbine engine (e.g. M1 Abrams, T-80, Jet Auxiliary Power Unit)."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    signal = np.zeros(total_samples)

    # High-pitched compressor stages & blade pass tones
    stages = [1.0, 1.62, 2.0, 2.45, 3.1]
    for s in stages:
        freq = spool_freq * s
        if freq < SAMPLE_RATE / 2:
            signal += (0.25 / np.sqrt(s)) * np.sin(2 * np.pi * freq * t)

    # Low rumble & air intake sub-bass
    signal += sub_bass * np.sin(2 * np.pi * drone_freq * t)
    signal += (sub_bass * 0.5) * np.sin(2 * np.pi * (drone_freq * 2.0) * t)

    # Heavy air suction & exhaust roar
    pink = generate_colored_noise(total_samples, "pink")
    brown = generate_colored_noise(total_samples, "brown")
    air_roar = 0.7 * brown + 0.3 * pink
    signal += exhaust_roar * air_roar

    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.004)) + 0.08 * generate_colored_noise(total_samples, "pink")

    return make_seamless_loop(left), make_seamless_loop(right)


def synth_jet_engine(
    duration: float = 3.5,
    rpm_tone: float = 650.0,
    turbofan_whine: float = 3400.0,
    afterburner: bool = False,
    thrust_power: float = 0.7,
) -> tuple[np.ndarray, np.ndarray]:
    """Military jet fighter engine (afterburning supersonic turbofan)."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    signal = np.zeros(total_samples)

    # Core engine shaft tones
    for h in [1, 2, 3, 5]:
        signal += (0.2 / h) * np.sin(2 * np.pi * (rpm_tone * h) * t)

    # Fan blade pass scream
    signal += 0.35 * np.sin(2 * np.pi * turbofan_whine * t)
    signal += 0.20 * np.sin(2 * np.pi * (turbofan_whine * 1.5) * t)

    # High-velocity turbulent jet exhaust
    exhaust_noise = generate_colored_noise(total_samples, "brown")
    signal += thrust_power * exhaust_noise

    # Afterburner crackle & roar
    if afterburner:
        crackle = np.random.choice([0.0, 1.0], size=total_samples, p=[0.97, 0.03])
        crackle_burst = generate_colored_noise(total_samples, "white") * crackle * 1.5
        ab_roar = generate_colored_noise(total_samples, "pink") * 0.8
        signal = np.tanh(signal * 1.4 + ab_roar + crackle_burst)

    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.005)) + 0.1 * generate_colored_noise(total_samples, "pink")

    return make_seamless_loop(left), make_seamless_loop(right)


def synth_helicopter_rotor(
    duration: float = 3.5,
    rotor_rpm: float = 310.0,
    blades: int = 4,
    tail_factor: float = 4.7,
    blade_slap: float = 0.65,
    engine_whine_freq: float = 1800.0,
) -> tuple[np.ndarray, np.ndarray]:
    """Heavy attack/transport helicopter rotor blade slap with turboshaft and tail rotor."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    main_freq = (rotor_rpm / 60.0) * blades
    tail_freq = (rotor_rpm / 60.0) * tail_factor

    signal = np.zeros(total_samples)

    # Blade slap: sharp periodic pressure pulse with exponential decay
    pulse_phase = (t * main_freq) % 1.0
    slap_impulse = np.exp(-pulse_phase * 18.0) * np.sin(2 * np.pi * 95.0 * t)
    signal += blade_slap * slap_impulse

    # Rotor air displacement swish (cyclical modulated noise)
    swish_mod = 0.5 * (1.0 + np.sin(2 * np.pi * main_freq * t))
    swish_noise = generate_colored_noise(total_samples, "pink")
    signal += 0.45 * swish_noise * swish_mod

    # Tail rotor high-speed buzz
    signal += 0.25 * np.sin(2 * np.pi * tail_freq * t)
    signal += 0.15 * np.sin(2 * np.pi * (tail_freq * 2) * t)

    # Turboshaft engine whine
    engine_tone = 0.2 * np.sin(2 * np.pi * engine_whine_freq * t)
    signal += engine_tone

    # Dynamic stereo panning to emulate rotor rotation through air
    pan_mod = np.sin(2 * np.pi * main_freq * t)
    left = signal * (1.0 + 0.3 * pan_mod)
    right = signal * (1.0 - 0.3 * pan_mod)

    return make_seamless_loop(left), make_seamless_loop(right)


def synth_marine_vessel(
    duration: float = 3.5,
    engine_rpm: float = 2100.0,
    prop_cavitation: float = 0.5,
    hull_wash: float = 0.4,
) -> tuple[np.ndarray, np.ndarray]:
    """High-speed naval interceptor / combat boat / patrol craft."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    prop_freq = (engine_rpm / 60.0) / 2.0  # gear reduction
    signal = np.zeros(total_samples)

    # Inboard marine engine thrum
    for h in [1, 2, 3, 4]:
        signal += (0.3 / h) * np.sin(2 * np.pi * (prop_freq * h) * t)

    # Propeller underwater cavitation pulses
    cavitation_pulse = (np.sin(2 * np.pi * prop_freq * t) ** 4) * generate_colored_noise(total_samples, "brown")
    signal += prop_cavitation * cavitation_pulse

    # Water spray & bow wake wash
    water_noise = generate_colored_noise(total_samples, "pink")
    wave_surge = 0.5 * (1.0 + 0.3 * np.sin(2 * np.pi * 1.5 * t))
    signal += hull_wash * water_noise * wave_surge

    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.003)) + 0.07 * generate_colored_noise(total_samples, "pink")

    return make_seamless_loop(left), make_seamless_loop(right)


def synth_drone_multirotor(
    duration: float = 3.5,
    motor_freq: float = 280.0,
    brushless_pwm: float = 3800.0,
    high_buzz: float = 0.45,
) -> tuple[np.ndarray, np.ndarray]:
    """Unmanned multi-rotor / reconnaissance drone / loitering munition."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    signal = np.zeros(total_samples)

    # 4 distinct motors with slight RPM detuning for authentic multi-rotor beating
    detunes = [1.0, 1.012, 0.988, 1.005]
    for d in detunes:
        freq = motor_freq * d
        signal += 0.2 * np.sin(2 * np.pi * freq * t)
        signal += 0.15 * np.sin(2 * np.pi * (freq * 2.0) * t)
        signal += 0.1 * np.sin(2 * np.pi * (freq * 3.0) * t)

    # High frequency electric brushless PWM switching whine
    signal += 0.18 * np.sin(2 * np.pi * brushless_pwm * t)
    signal += 0.10 * np.sin(2 * np.pi * (brushless_pwm * 1.5) * t)

    # Aerodynamic propeller micro-turbulence
    prop_buzz = generate_colored_noise(total_samples, "pink")
    signal += high_buzz * prop_buzz

    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.002)) + 0.05 * generate_colored_noise(total_samples, "pink")

    return make_seamless_loop(left), make_seamless_loop(right)


def synth_scifi_experimental(
    duration: float = 3.5,
    carrier_freq: float = 120.0,
    warp_mod: float = 8.0,
    plasma_flux: float = 0.4,
) -> tuple[np.ndarray, np.ndarray]:
    """Futuristic heavy hover-tank / railgun carrier / ion dropship."""
    total_samples = int(SAMPLE_RATE * (duration + 0.3))
    t = np.linspace(0, total_samples / SAMPLE_RATE, total_samples, endpoint=False)

    # FM synthesis for magnetic levitation hum
    modulator = np.sin(2 * np.pi * warp_mod * t)
    signal = 0.5 * np.sin(2 * np.pi * carrier_freq * t + 2.5 * modulator)
    signal += 0.3 * np.sin(2 * np.pi * (carrier_freq * 0.5) * t)  # subharmonic
    signal += 0.2 * np.sin(2 * np.pi * (carrier_freq * 3.0) * t + 1.2 * modulator)

    # Plasma discharge wash
    plasma_noise = generate_colored_noise(total_samples, "pink")
    signal += plasma_flux * plasma_noise * (0.8 + 0.2 * modulator)

    left = signal
    right = np.roll(signal, int(SAMPLE_RATE * 0.004))
    return make_seamless_loop(left), make_seamless_loop(right)


# ============================================================================
# MASTER SYNTHESIS SUITE
# ============================================================================

SYNTH_ROSTER = [
    # 1. Main Battle Tanks & Heavy Armor
    ("synth_leopard2_diesel_idle_loop_01.wav", synth_diesel_engine, {"rpm": 800, "cylinders": 12, "turbo_freq": 2400, "chatter": 0.3, "deep_rumble": 0.5}),
    ("synth_challenger2_v12_loop_01.wav", synth_diesel_engine, {"rpm": 820, "cylinders": 12, "turbo_freq": 2100, "chatter": 0.35, "deep_rumble": 0.55}),
    ("synth_merkava_iv_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 850, "cylinders": 12, "turbo_freq": 2600, "chatter": 0.28, "deep_rumble": 0.48}),
    ("synth_type99a_heavy_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 900, "cylinders": 12, "turbo_freq": 2300, "chatter": 0.32, "deep_rumble": 0.52}),
    ("synth_k2_blackpanther_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 880, "cylinders": 12, "turbo_freq": 2700, "chatter": 0.25, "deep_rumble": 0.45}),
    ("synth_abrams_sepv3_turbine_loop_01.wav", synth_gas_turbine, {"spool_freq": 1600, "drone_freq": 90, "exhaust_roar": 0.7, "sub_bass": 0.6}),
    ("synth_t80u_gas_turbine_loop_01.wav", synth_gas_turbine, {"spool_freq": 1750, "drone_freq": 95, "exhaust_roar": 0.75, "sub_bass": 0.55}),

    # 2. Wheeled IFVs & Armored Recon
    ("synth_stryker_m1126_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 950, "cylinders": 6, "turbo_freq": 2800, "chatter": 0.22, "deep_rumble": 0.38}),
    ("synth_boxer_mrav_8x8_loop_01.wav", synth_diesel_engine, {"rpm": 920, "cylinders": 8, "turbo_freq": 2500, "chatter": 0.26, "deep_rumble": 0.42}),
    ("synth_patria_amv_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 940, "cylinders": 6, "turbo_freq": 2900, "chatter": 0.20, "deep_rumble": 0.36}),
    ("synth_btr82a_twin_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 1050, "cylinders": 8, "turbo_freq": 2200, "chatter": 0.38, "deep_rumble": 0.46}),
    ("synth_vbc_centauro_turbo_loop_01.wav", synth_diesel_engine, {"rpm": 1000, "cylinders": 8, "turbo_freq": 3100, "chatter": 0.24, "deep_rumble": 0.40}),

    # 3. Self-Propelled Howitzers & Heavy Artillery
    ("synth_pzh2000_howitzer_engine_loop_01.wav", synth_diesel_engine, {"rpm": 780, "cylinders": 10, "turbo_freq": 1950, "chatter": 0.36, "deep_rumble": 0.60}),
    ("synth_m109a7_paladin_engine_loop_01.wav", synth_diesel_engine, {"rpm": 820, "cylinders": 8, "turbo_freq": 2100, "chatter": 0.34, "deep_rumble": 0.58}),
    ("synth_caesar_6x6_heavy_diesel_loop_01.wav", synth_diesel_engine, {"rpm": 860, "cylinders": 6, "turbo_freq": 2400, "chatter": 0.28, "deep_rumble": 0.45}),

    # 4. Fighter Jets & Strike Bombers
    ("synth_typhoon_twin_jet_loop_01.wav", synth_jet_engine, {"rpm_tone": 720, "turbofan_whine": 3600, "afterburner": False, "thrust_power": 0.72}),
    ("synth_rafale_m88_turbofan_loop_01.wav", synth_jet_engine, {"rpm_tone": 750, "turbofan_whine": 3800, "afterburner": False, "thrust_power": 0.70}),
    ("synth_j20_stealth_fighter_loop_01.wav", synth_jet_engine, {"rpm_tone": 680, "turbofan_whine": 3200, "afterburner": True, "thrust_power": 0.85}),
    ("synth_jas39_gripen_jet_loop_01.wav", synth_jet_engine, {"rpm_tone": 780, "turbofan_whine": 4000, "afterburner": False, "thrust_power": 0.65}),
    ("synth_f22_raptor_thrust_loop_01.wav", synth_jet_engine, {"rpm_tone": 700, "turbofan_whine": 3500, "afterburner": True, "thrust_power": 0.88}),
    ("synth_ac130_spectre_gunship_loop_01.wav", synth_jet_engine, {"rpm_tone": 450, "turbofan_whine": 1800, "afterburner": False, "thrust_power": 0.80}),
    ("synth_c17_heavy_transport_jet_loop_01.wav", synth_jet_engine, {"rpm_tone": 520, "turbofan_whine": 2200, "afterburner": False, "thrust_power": 0.82}),

    # 5. Attack & Stealth Helicopters
    ("synth_comanche_rah66_stealth_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 340, "blades": 5, "tail_factor": 5.2, "blade_slap": 0.45, "engine_whine_freq": 2400}),
    ("synth_tiger_attack_heli_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 320, "blades": 4, "tail_factor": 4.6, "blade_slap": 0.62, "engine_whine_freq": 1900}),
    ("synth_ah1z_viper_twin_blade_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 290, "blades": 4, "tail_factor": 4.8, "blade_slap": 0.72, "engine_whine_freq": 1750}),
    ("synth_v280_valor_tiltrotor_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 380, "blades": 3, "tail_factor": 3.0, "blade_slap": 0.58, "engine_whine_freq": 2100}),

    # 6. Heavy Transport Helicopters
    ("synth_chinook_ch47_twin_rotor_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 225, "blades": 3, "tail_factor": 1.0, "blade_slap": 0.85, "engine_whine_freq": 1400}),
    ("synth_stallion_ch53k_heavy_lift_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 250, "blades": 7, "tail_factor": 4.2, "blade_slap": 0.80, "engine_whine_freq": 1600}),
    ("synth_mi26_colossal_halo_rotor_loop_01.wav", synth_helicopter_rotor, {"rotor_rpm": 210, "blades": 8, "tail_factor": 4.0, "blade_slap": 0.92, "engine_whine_freq": 1350}),

    # 7. Fast Attack Marine Boats & Amphibious
    ("synth_cb90_fast_assault_boat_loop_01.wav", synth_marine_vessel, {"engine_rpm": 2300, "prop_cavitation": 0.55, "hull_wash": 0.48}),
    ("synth_mark6_patrol_interceptor_loop_01.wav", synth_marine_vessel, {"engine_rpm": 2000, "prop_cavitation": 0.60, "hull_wash": 0.52}),
    ("synth_lcac_hovercraft_turbine_loop_01.wav", synth_gas_turbine, {"spool_freq": 1900, "drone_freq": 75, "exhaust_roar": 0.82, "sub_bass": 0.65}),
    ("synth_riverine_stealth_boat_loop_01.wav", synth_marine_vessel, {"engine_rpm": 1800, "prop_cavitation": 0.35, "hull_wash": 0.40}),

    # 8. Unmanned Drones & Loitering Munitions
    ("synth_mq9_reaper_pusher_prop_loop_01.wav", synth_diesel_engine, {"rpm": 2200, "cylinders": 4, "turbo_freq": 3400, "chatter": 0.15, "deep_rumble": 0.25}),
    ("synth_switchblade_suicide_drone_loop_01.wav", synth_drone_multirotor, {"motor_freq": 420, "brushless_pwm": 5200, "high_buzz": 0.65}),
    ("synth_ghostbat_loyal_wingman_loop_01.wav", synth_jet_engine, {"rpm_tone": 820, "turbofan_whine": 4200, "afterburner": False, "thrust_power": 0.68}),
    ("synth_micro_recon_quadcopter_loop_01.wav", synth_drone_multirotor, {"motor_freq": 550, "brushless_pwm": 6800, "high_buzz": 0.50}),
    ("synth_mantis_autonomous_ugv_loop_01.wav", synth_drone_multirotor, {"motor_freq": 180, "brushless_pwm": 2400, "high_buzz": 0.30}),

    # 9. Futuristic Prototypes & Advanced Systems
    ("synth_gauss_tank_hyper_turbine_loop_01.wav", synth_scifi_experimental, {"carrier_freq": 140, "warp_mod": 10, "plasma_flux": 0.55}),
    ("synth_maglev_hover_interceptor_loop_01.wav", synth_scifi_experimental, {"carrier_freq": 180, "warp_mod": 14, "plasma_flux": 0.45}),
    ("synth_suborbital_dropship_ion_loop_01.wav", synth_scifi_experimental, {"carrier_freq": 90, "warp_mod": 6, "plasma_flux": 0.70}),
]


def main() -> None:
    print(f"Beginning procedural vehicle audio synthesis: {len(SYNTH_ROSTER)} sound sets...")
    SOUNDS_DIR.mkdir(parents=True, exist_ok=True)

    generated_count = 0
    total_bytes = 0

    for filename, synth_fn, kwargs in SYNTH_ROSTER:
        target_path = SOUNDS_DIR / filename
        left, right = synth_fn(**kwargs)
        write_wav_file(target_path, left, right)
        size = target_path.stat().st_size
        total_bytes += size
        generated_count += 1
        print(f"  [OK] Synthesized {filename} ({size // 1024} KB)")

    mb = total_bytes / (1024 * 1024)
    print(f"\nSuccessfully generated {generated_count} vehicle audio files ({mb:.2f} MB) in {SOUNDS_DIR}.")


if __name__ == "__main__":
    main()
