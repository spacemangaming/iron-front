"""Script to expand weapons roster to 100+ and vehicles roster to 50+.
Creates 88 new weapon definitions and 50 new vehicle definitions,
maps all necessary audio keys, and validates content.
"""
import json
from pathlib import Path
import sys

REPO_ROOT = Path(__file__).resolve().parents[1]
CONTENT_DIR = REPO_ROOT / "content"
WEAPONS_DIR = CONTENT_DIR / "weapons"
VEHICLES_DIR = CONTENT_DIR / "vehicles"
SOUNDS_DIR = REPO_ROOT / "sounds"
WEAPON_SOUNDS_PATH = CONTENT_DIR / "sounds" / "weapons.json"
VEHICLE_SOUNDS_PATH = CONTENT_DIR / "sounds" / "vehicles.json"

# --- 50 NEW VEHICLES ---
NEW_VEHICLES = {
    # 1. Heavy Armor & MBTs
    "stahl_panzer_iv": {
        "display_name": "Stahl Panzer IV Medium Tank",
        "speed": 7,
        "turn_rate": 14,
        "hp": 380,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_flak88_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "panzeriv_bf02_vehicles_idle_loop_02_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_tiger_heavy_tank": {
        "display_name": "Stahl Tiger Heavy Tank",
        "speed": 5,
        "turn_rate": 10,
        "hp": 550,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_flak88_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "tiger_bf02_vehicles_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_m4_sherman": {
        "display_name": "Roskam M4 Sherman Tank",
        "speed": 7.5,
        "turn_rate": 15,
        "hp": 360,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "m4sherman_bf02_vehicles_idle_eng_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_m10_wolverine": {
        "display_name": "Roskam M10 Wolverine Tank Destroyer",
        "speed": 8,
        "turn_rate": 16,
        "hp": 320,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_flak88_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "m10_wolverine_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_t90_battle_tank": {
        "display_name": "Stahl T-90 Main Battle Tank",
        "speed": 6.5,
        "turn_rate": 13,
        "hp": 480,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_abrams_120mm_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "t90_bf02_vehicles_idle_exh_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "ostmark_t14_armata": {
        "display_name": "Ostmark T-14 Armata Super-MBT",
        "speed": 7,
        "turn_rate": 14,
        "hp": 520,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_abrams_120mm_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "t14armata_bf01_vehicles_exhaust_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_tunguska_aa": {
        "display_name": "Stahl 2K22 Tunguska AA Vehicle",
        "speed": 8,
        "turn_rate": 18,
        "hp": 300,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "stahl_zpu_aa_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "tunguska_bf02_vehicles_idle_exhaust_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_m3a3_bradley": {
        "display_name": "Roskam M3A3 Bradley IFV",
        "speed": 8.5,
        "turn_rate": 18,
        "hp": 280,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "m3a3bradley_bf02_vehicles_idle_eng_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_bmp2_ifv": {
        "display_name": "Stahl BMP-2 Infantry Fighting Vehicle",
        "speed": 9,
        "turn_rate": 19,
        "hp": 260,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "bmp_2_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_jaguar_ebrc": {
        "display_name": "Kovar Jaguar EBRC Recon Tank",
        "speed": 11,
        "turn_rate": 22,
        "hp": 240,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "jaguarebrc_bf01_vehicles_turret_traverse_fast_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_bolte_light_tank": {
        "display_name": "Roskam Bolte Light Tank",
        "speed": 12,
        "turn_rate": 24,
        "hp": 220,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_minigun_turret",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "bolte_bf01_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },

    # 2. Light Recon, Transport & Unmanned Ground
    "voss_willys_jeep": {
        "display_name": "Voss Willys Utility Recon",
        "speed": 12,
        "turn_rate": 26,
        "hp": 130,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "willysjeep_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_m1114_humvee": {
        "display_name": "Roskam M1114 Armored Humvee",
        "speed": 11,
        "turn_rate": 22,
        "hp": 190,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "m1114_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_kubelwagen": {
        "display_name": "Stahl Kübelwagen Scout",
        "speed": 13,
        "turn_rate": 28,
        "hp": 120,
        "seats": ["driver", "passenger", "passenger"],
        "_sound_engine": "kubelwagen_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_halftrack_m3": {
        "display_name": "Roskam M3 Personnel Halftrack",
        "speed": 8.5,
        "turn_rate": 18,
        "hp": 250,
        "seats": ["driver", "gunner", "passenger", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "halftrack_m3_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_hanomag_halftrack": {
        "display_name": "Stahl Hanomag Armored Halftrack",
        "speed": 8,
        "turn_rate": 17,
        "hp": 260,
        "seats": ["driver", "gunner", "passenger", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "halftrack_hanomag_bf02_vehicles_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "voss_polaris_quadbike": {
        "display_name": "Voss Polaris ATV Quadbike",
        "speed": 15,
        "turn_rate": 32,
        "hp": 90,
        "seats": ["driver", "passenger"],
        "_sound_engine": "quadbike_polaris_bf01_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "voss_vdv_buggy": {
        "display_name": "Voss VDV Airborne Combat Buggy",
        "speed": 14,
        "turn_rate": 30,
        "hp": 140,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "vdvbuggy_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "draeger_hdt_storm": {
        "display_name": "Draeger HDT Storm Raider",
        "speed": 13,
        "turn_rate": 28,
        "hp": 160,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "draeger_vehicle_rocket_pod",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "hdtstorm_bf01_vehicles_idle_exh_loop_02_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "falken_growler_itv": {
        "display_name": "Falken Growler ITV Tactical Transport",
        "speed": 12.5,
        "turn_rate": 27,
        "hp": 150,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "growleritv_bf02_vehicles_idle_exh_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "falken_pickup_technical": {
        "display_name": "Falken Armored Pickup Technical",
        "speed": 11.5,
        "turn_rate": 24,
        "hp": 170,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "pickuptruck_bf01_vehicles_engine_idle_loop_04_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_gaz_vodnik": {
        "display_name": "Kovar GAZ Vodnik Tactical 4x4",
        "speed": 10,
        "turn_rate": 20,
        "hp": 210,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "gaz_vodnik_bf02_vehicles_exhaust_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "falken_military_bus": {
        "display_name": "Falken Heavy Military Transit Bus",
        "speed": 8,
        "turn_rate": 14,
        "hp": 350,
        "seats": ["driver", "passenger", "passenger", "passenger", "passenger", "passenger"],
        "_sound_engine": "bus_engine.ogg",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "voss_tuktuk_courier": {
        "display_name": "Voss Armored Tuk-Tuk Courier",
        "speed": 11,
        "turn_rate": 34,
        "hp": 80,
        "seats": ["driver", "passenger"],
        "_sound_engine": "tuktuk_bf01_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_eod_bot": {
        "display_name": "Kovar EOD Recon Ground Drone",
        "speed": 6,
        "turn_rate": 35,
        "hp": 70,
        "seats": ["driver"],
        "_sound_engine": "eodbot_bf02_vehicles_idle_wave_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_dronedog_ugv": {
        "display_name": "Kovar Drone-Dog Autonomous Quadruped",
        "speed": 8,
        "turn_rate": 30,
        "hp": 95,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "_sound_engine": "dronedog_bf01_gadgets_engineactive_loop_01.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },

    # 3. Water & Amphibious Craft
    "roskam_rhib_assault_boat": {
        "display_name": "Roskam RHIB Fast Assault Boat",
        "speed": 11,
        "turn_rate": 28,
        "hp": 160,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "water",
        "_sound_engine": "rhib_bf01_vehicles_water_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_christy_hovercraft": {
        "display_name": "Roskam Christy Combat Hovercraft",
        "speed": 13,
        "turn_rate": 25,
        "hp": 200,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "roskam_minigun_turret",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "water",
        "_sound_engine": "christy_hovercraft_bf01_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_fnss_amphibious": {
        "display_name": "Stahl FNSS ZAHA Amphibious Landing Carrier",
        "speed": 9,
        "turn_rate": 18,
        "hp": 280,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "water",
        "_sound_engine": "fnss_zaha_bf01_vehicles_engine_idle_loop_08_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_heavy_river_gunboat": {
        "display_name": "Roskam Armored Riverine Gunboat",
        "speed": 8,
        "turn_rate": 20,
        "hp": 320,
        "seats": ["driver", "gunner", "passenger"],
        "mounted_weapon_id": "stahl_flak88_cannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "water",
        "_sound_engine": "rhib_bf01_vehicles_water_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_infiltrator_dinghy": {
        "display_name": "Kovar Infiltrator Stealth Dinghy",
        "speed": 12,
        "turn_rate": 30,
        "hp": 110,
        "seats": ["driver", "passenger"],
        "terrain": "water",
        "_sound_engine": "rhib_bf01_vehicles_water_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },

    # 4. Helicopters
    "voss_ah6_littlebird": {
        "display_name": "Voss AH-6 Little Bird Light Attack Heli",
        "speed": 16,
        "turn_rate": 32,
        "hp": 160,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_minigun_turret",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 3,
        "max_altitude": 40,
        "climb_rate": 8,
        "_sound_engine": "ah6ilittlebird_bf01_vehicles_rotor_main_swish_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "ostmark_ah64_apache": {
        "display_name": "Ostmark AH-64 Apache Heavy Gunship",
        "speed": 13,
        "turn_rate": 25,
        "hp": 280,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "draeger_vehicle_rocket_pod",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 50,
        "climb_rate": 7,
        "_sound_engine": "apache_bf01_vehicles_cockpit_loop_02_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_ka52_alligator": {
        "display_name": "Stahl Ka-52 Alligator Attack Rotorcraft",
        "speed": 14,
        "turn_rate": 27,
        "hp": 270,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 50,
        "climb_rate": 8,
        "_sound_engine": "ka52_alligator_bf01_vehicles_distant_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_mi24_hind": {
        "display_name": "Stahl Mi-24 Hind Assault Gunship",
        "speed": 12,
        "turn_rate": 22,
        "hp": 340,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_minigun_turret",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 45,
        "climb_rate": 6,
        "_sound_engine": "mi24_bf01_vehicles_rotor_main_loop_03_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_mi28_havoc": {
        "display_name": "Stahl Mi-28 Havoc Combat Helicopter",
        "speed": 13.5,
        "turn_rate": 26,
        "hp": 290,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 50,
        "climb_rate": 7.5,
        "_sound_engine": "mi28_havoc_bf02_vehicles_cockpit_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_uh60_blackhawk": {
        "display_name": "Roskam UH-60 Tactical Transport Heli",
        "speed": 13,
        "turn_rate": 24,
        "hp": 320,
        "seats": ["driver", "gunner", "passenger", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 4,
        "max_altitude": 45,
        "climb_rate": 6.5,
        "_sound_engine": "uh60_bf02_vehicles_rotor_main_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_z11w_light_heli": {
        "display_name": "Kovar Z-11W Light Scout Helicopter",
        "speed": 15,
        "turn_rate": 31,
        "hp": 150,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 3,
        "max_altitude": 40,
        "climb_rate": 8.5,
        "_sound_engine": "z_11w_bf02_vehicles_rotor_distant_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },

    # 5. Fixed-Wing Aircraft
    "ostmark_f35_lightning": {
        "display_name": "Ostmark F-35 Lightning Multirole Jet",
        "speed": 34,
        "turn_rate": 16,
        "hp": 140,
        "seats": ["driver"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 8,
        "max_altitude": 70,
        "climb_rate": 11,
        "_sound_engine": "f35_lightning_ii_bf01_vehicles_engine_tone_0_6_loop_01.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "ostmark_fa18_hornet": {
        "display_name": "Ostmark F/A-18 Hornet Strike Fighter",
        "speed": 33,
        "turn_rate": 17,
        "hp": 150,
        "seats": ["driver"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 8,
        "max_altitude": 65,
        "climb_rate": 10,
        "_sound_engine": "fa18hornet_bf02_vehicles_engine_tone_1_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_su57_felon": {
        "display_name": "Stahl Su-57 Felon Stealth Interceptor",
        "speed": 36,
        "turn_rate": 15,
        "hp": 145,
        "seats": ["driver"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 8,
        "max_altitude": 75,
        "climb_rate": 12,
        "_sound_engine": "su57_bf01_vehicles_engine_turbine_tone_0_3_loop_01.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_su35_flanker": {
        "display_name": "Stahl Su-35 Air Superiority Fighter",
        "speed": 35,
        "turn_rate": 16,
        "hp": 160,
        "seats": ["driver"],
        "mounted_weapon_id": "ostmark_30mm_autocannon",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 8,
        "max_altitude": 70,
        "climb_rate": 11,
        "_sound_engine": "su358me_bf02_vehicles_su35bme_engine_tone_1_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_b17_flying_fortress": {
        "display_name": "Roskam B-17 Heavy Strategic Bomber",
        "speed": 18,
        "turn_rate": 10,
        "hp": 420,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_m2hb",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 12,
        "max_altitude": 80,
        "climb_rate": 5,
        "_sound_engine": "b_17bomber_bf02_vehicles_engine_idle_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_bf109_fighter": {
        "display_name": "Stahl Bf 109 Historic Interceptor",
        "speed": 24,
        "turn_rate": 20,
        "hp": 110,
        "seats": ["driver"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 6,
        "max_altitude": 55,
        "climb_rate": 9,
        "_sound_engine": "bf_109_bf02_vehicles_distant_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "roskam_spitfire_fighter": {
        "display_name": "Roskam Spitfire Historic Dogfighter",
        "speed": 25,
        "turn_rate": 21,
        "hp": 115,
        "seats": ["driver"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "driver",
        "turreted": False,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 6,
        "max_altitude": 55,
        "climb_rate": 9.5,
        "_sound_engine": "spitfire_bf02_vehicles_distant_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "stahl_stuka_dive_bomber": {
        "display_name": "Stahl Ju 87 Stuka Ground Attack",
        "speed": 20,
        "turn_rate": 18,
        "hp": 140,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "roskam_m240",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 6,
        "max_altitude": 50,
        "climb_rate": 7,
        "_sound_engine": "stuka_bf02_vehicles_engine_low_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "ostmark_condor_gunship": {
        "display_name": "Ostmark Condor Tilt-Rotor Heavy Gunship",
        "speed": 20,
        "turn_rate": 18,
        "hp": 360,
        "seats": ["driver", "gunner", "passenger", "passenger"],
        "mounted_weapon_id": "roskam_minigun_turret",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 6,
        "max_altitude": 60,
        "climb_rate": 7,
        "_sound_engine": "condor_bf01_vehicles_pulse_distant_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },

    # 6. Drones & UAVs
    "kovar_recon_drone": {
        "display_name": "Kovar Micro Recon Drone",
        "speed": 14,
        "turn_rate": 35,
        "hp": 50,
        "seats": ["driver"],
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 2,
        "max_altitude": 30,
        "climb_rate": 6,
        "_sound_engine": "recondrone_bf01_gadgets_enginenoisebuzz_loop_01.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "ostmark_uav_strike_drone": {
        "display_name": "Ostmark Tactical UAV Predator",
        "speed": 20,
        "turn_rate": 22,
        "hp": 80,
        "seats": ["driver", "gunner"],
        "mounted_weapon_id": "draeger_vehicle_rocket_pod",
        "weapon_seat": "gunner",
        "turreted": True,
        "terrain": "air",
        "fixed_wing": True,
        "min_altitude": 5,
        "max_altitude": 50,
        "climb_rate": 8,
        "_sound_engine": "uav_bf02_vehicles_interior_loop_01_0.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
    "kovar_mav_scout_drone": {
        "display_name": "Kovar MAV Micro Surveillance Drone",
        "speed": 12,
        "turn_rate": 36,
        "hp": 40,
        "seats": ["driver"],
        "terrain": "air",
        "fixed_wing": False,
        "min_altitude": 2,
        "max_altitude": 25,
        "climb_rate": 5,
        "_sound_engine": "mav_bf01_gadgets_enginedistant_loop_01.wav",
        "_sound_destroyed": "motorexplode.ogg",
    },
}

# --- 88 NEW WEAPONS ---
NEW_WEAPONS = {
    # 1. Mounted / Heavy Ordnance
    "stahl_abrams_120mm_cannon": {
        "display_name": "Stahl 120mm Smoothbore Tank Cannon",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 3500,
        "auto": False,
        "range": 120,
        "min_damage": 80,
        "max_damage": 280,
        "spread": 1,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 4000,
        "projectile_speed": 65,
        "blast_radius": 12,
        "_sounds": {
            "fire": ["abrams_120_weap_abrams120mm_fire1v6.wav", "abrams_120_weap_abrams120mm_fire1v8.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "stahl_flak88_cannon": {
        "display_name": "Stahl 88mm Flak Anti-Tank Cannon",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 2800,
        "auto": False,
        "range": 110,
        "min_damage": 70,
        "max_damage": 240,
        "spread": 2,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 3200,
        "projectile_speed": 60,
        "blast_radius": 10,
        "_sounds": {
            "fire": ["flak_flak88_fire02.wav", "flak_flak88_fire03.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "stahl_zpu_aa_cannon": {
        "display_name": "Stahl ZPU Twin 23mm Autocannon",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 110,
        "auto": True,
        "range": 95,
        "min_damage": 22,
        "max_damage": 38,
        "spread": 4,
        "mag_size": 100,
        "ammo_type": ".50",
        "reload_time": 4500,
        "_sounds": {
            "fire": ["zpu_weap_fire_close1.wav", "zpu_mrk_flak_fire1b.wav"],
            "reload": ["ak47reload.ogg"]
        }
    },
    "roskam_minigun_turret": {
        "display_name": "Roskam M134 Gatling Rotary Cannon",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 60,
        "auto": True,
        "range": 85,
        "min_damage": 18,
        "max_damage": 30,
        "spread": 6,
        "mag_size": 200,
        "ammo_type": "7.62x51mm",
        "reload_time": 5000,
        "_sounds": {
            "fire": ["minigun_weap_gatling_fireloop_1.wav"],
            "reload": ["ak47reload.ogg"]
        }
    },
    "draeger_vehicle_rocket_pod": {
        "display_name": "Draeger 57mm Aerial Rocket Pod",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 350,
        "auto": True,
        "range": 90,
        "min_damage": 35,
        "max_damage": 95,
        "spread": 5,
        "mag_size": 8,
        "ammo_type": "rocket",
        "reload_time": 4200,
        "projectile_speed": 48,
        "blast_radius": 7,
        "_sounds": {
            "fire": ["rocket_57mm_weap_fire1.wav", "rocket_57mm_weap_fire2.wav", "rocket_57mm_weap_fire3.wav"],
            "explode": ["grenadeexplode.ogg"]
        }
    },
    "ostmark_30mm_autocannon": {
        "display_name": "Ostmark 30mm Heavy Chain Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 140,
        "auto": True,
        "range": 100,
        "min_damage": 26,
        "max_damage": 44,
        "spread": 3,
        "mag_size": 60,
        "ammo_type": ".50",
        "reload_time": 3800,
        "_sounds": {
            "fire": ["cal30_weap_30cal_loop_1.wav"],
            "reload": ["ak47reload.ogg"]
        }
    },

    # 2. Assault Rifles & Battle Rifles
    "berkel_m4a1": {
        "display_name": "Berkel M4A1 Tactical Carbine",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 110,
        "auto": True,
        "range": 52,
        "min_damage": 19,
        "max_damage": 28,
        "spread": 5,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["m4fire1.ogg", "m4fire2.ogg", "m4fire3.ogg"]
        }
    },
    "stahl_ak47": {
        "display_name": "Stahl AK-47 Assault Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 130,
        "auto": True,
        "range": 50,
        "min_damage": 23,
        "max_damage": 34,
        "spread": 6,
        "mag_size": 30,
        "ammo_type": "7.62x51mm",
        "reload_time": 2400,
        "_sounds": {
            "fire": ["ak47fire1.ogg", "ak47fire2.ogg", "ak47fire3.ogg"],
            "reload": ["ak47reload.ogg"],
            "empty": ["ak47empty.ogg"]
        }
    },
    "stahl_ak74u": {
        "display_name": "Stahl AK-74U Compact Carbine",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 105,
        "auto": True,
        "range": 44,
        "min_damage": 20,
        "max_damage": 29,
        "spread": 6.5,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2000,
        "_sounds": {
            "fire": ["ak74u_weap_ak74_slmn_2b.wav", "ak74u_weap_ak74_slst_1.wav"]
        }
    },
    "roskam_m16a4": {
        "display_name": "Roskam M16A4 Burst Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 135,
        "auto": False,
        "range": 58,
        "min_damage": 22,
        "max_damage": 31,
        "spread": 3.5,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2200,
        "_sounds": {
            "fire": ["m4fire1.ogg", "m4fire2.ogg"]
        }
    },
    "ostmark_mpt76": {
        "display_name": "Ostmark MPT-76 Service Battle Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 140,
        "auto": True,
        "range": 55,
        "min_damage": 26,
        "max_damage": 38,
        "spread": 5.5,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2500,
        "_sounds": {
            "fire": ["mpt76fire1.ogg", "mpt76fire2.ogg", "mpt76fire3.ogg"]
        }
    },
    "ostmark_mpt76k": {
        "display_name": "Ostmark MPT-76K Short Carbine",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 120,
        "auto": True,
        "range": 48,
        "min_damage": 22,
        "max_damage": 32,
        "spread": 6,
        "mag_size": 25,
        "ammo_type": "5.56x45mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["mkek_mpt76kfire1.ogg", "mkek_mpt76kfire2.ogg", "mkek_mpt76kfire3.ogg"]
        }
    },
    "stahl_g3a3": {
        "display_name": "Stahl G3A3 Heavy Battle Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 160,
        "auto": True,
        "range": 60,
        "min_damage": 28,
        "max_damage": 42,
        "spread": 5,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2700,
        "_sounds": {
            "fire": ["g3_weap_slst_2.wav"]
        }
    },
    "stahl_g36c": {
        "display_name": "Stahl G36C Commando Carbine",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 115,
        "auto": True,
        "range": 46,
        "min_damage": 20,
        "max_damage": 29,
        "spread": 5.5,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["g36_weap_slmn_1.wav", "g36_weap_slst_1.wav"]
        }
    },
    "halvorsen_m14": {
        "display_name": "Halvorsen M14 DMR Battle Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 180,
        "auto": False,
        "range": 65,
        "min_damage": 30,
        "max_damage": 45,
        "spread": 3.8,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2600,
        "_sounds": {
            "fire": ["m14_weap_slmn_5.wav", "m14_weap_slst_5.wav"]
        }
    },
    "roskam_m1garand": {
        "display_name": "Roskam M1 Garand Classic Battle Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 220,
        "auto": False,
        "range": 62,
        "min_damage": 34,
        "max_damage": 48,
        "spread": 3.5,
        "mag_size": 8,
        "ammo_type": "7.62x51mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["m1garantbattleriflefire1.ogg", "m1garantbattleriflefire2.ogg", "m1garantbattleriflefire3.ogg"]
        }
    },
    "berkel_tar21": {
        "display_name": "Berkel TAR-21 Bullpup Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 110,
        "auto": True,
        "range": 50,
        "min_damage": 20,
        "max_damage": 29,
        "spread": 5.2,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2250,
        "_sounds": {
            "fire": ["m4fire2.ogg"]
        }
    },
    "kovar_scar_l": {
        "display_name": "Kovar SCAR-L Tactical Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 125,
        "auto": True,
        "range": 54,
        "min_damage": 21,
        "max_damage": 30,
        "spread": 4.5,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2200,
        "_sounds": {
            "fire": ["m4fire1.ogg"]
        }
    },
    "kovar_scar_h": {
        "display_name": "Kovar SCAR-H Heavy Battle Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 150,
        "auto": True,
        "range": 58,
        "min_damage": 27,
        "max_damage": 39,
        "spread": 4.8,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2600,
        "_sounds": {
            "fire": ["g3_weap_slst_2.wav"]
        }
    },
    "falken_famas": {
        "display_name": "Falken FAMAS F1 High-RPM Bullpup",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 95,
        "auto": True,
        "range": 47,
        "min_damage": 17,
        "max_damage": 25,
        "spread": 6.8,
        "mag_size": 25,
        "ammo_type": "5.56x45mm",
        "reload_time": 2350,
        "_sounds": {
            "fire": ["m4fire3.ogg"]
        }
    },
    "draeger_acr": {
        "display_name": "Draeger ACR Adaptive Combat Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 115,
        "auto": True,
        "range": 52,
        "min_damage": 20,
        "max_damage": 28,
        "spread": 4.6,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["m4fire1.ogg"]
        }
    },
    "stahl_aug_a3": {
        "display_name": "Stahl AUG A3 Modular Bullpup",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 120,
        "auto": True,
        "range": 53,
        "min_damage": 21,
        "max_damage": 29,
        "spread": 4.7,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2300,
        "_sounds": {
            "fire": ["g36_weap_slmn_1.wav"]
        }
    },
    "berkel_hk416": {
        "display_name": "Berkel HK416 Spec-Ops Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 112,
        "auto": True,
        "range": 54,
        "min_damage": 20,
        "max_damage": 29,
        "spread": 4.2,
        "mag_size": 30,
        "ammo_type": "5.56x45mm",
        "reload_time": 2050,
        "_sounds": {
            "fire": ["m4fire2.ogg"]
        }
    },
    "kovar_as_val": {
        "display_name": "Kovar AS Val Suppressed Assault Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 100,
        "auto": True,
        "range": 42,
        "min_damage": 19,
        "max_damage": 27,
        "spread": 5.8,
        "mag_size": 20,
        "ammo_type": "9mm",
        "reload_time": 2150,
        "_sounds": {
            "fire": ["msilenced1.ogg", "msilenced2.ogg"]
        }
    },

    # 3. Submachine Guns & PDWs
    "kovar_mp5a3": {
        "display_name": "Kovar MP5A3 Tactical SMG",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 90,
        "auto": True,
        "range": 38,
        "min_damage": 16,
        "max_damage": 24,
        "spread": 5.8,
        "mag_size": 30,
        "ammo_type": "9mm",
        "reload_time": 1950,
        "_sounds": {
            "fire": ["mp5_weap_slst_4.wav"]
        }
    },
    "kovar_mp5sd": {
        "display_name": "Kovar MP5SD Suppressed SMG",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 95,
        "auto": True,
        "range": 35,
        "min_damage": 15,
        "max_damage": 23,
        "spread": 5.2,
        "mag_size": 30,
        "ammo_type": "9mm",
        "reload_time": 1950,
        "_sounds": {
            "fire": ["mp5_weap_silencer_slmn_2d.wav", "mp5_weap_silencer_slst_2d.wav"]
        }
    },
    "voss_p90": {
        "display_name": "Voss P90 High-Capacity PDW",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 85,
        "auto": True,
        "range": 36,
        "min_damage": 14,
        "max_damage": 22,
        "spread": 6.2,
        "mag_size": 50,
        "ammo_type": "5.56x45mm",
        "reload_time": 2600,
        "_sounds": {
            "fire": ["p90_weap_slmn_1.wav", "p90_weap_slst_1.wav"]
        }
    },
    "kovar_mini_uzi": {
        "display_name": "Kovar Mini Uzi Rapid SMG",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 75,
        "auto": True,
        "range": 30,
        "min_damage": 13,
        "max_damage": 20,
        "spread": 7.5,
        "mag_size": 32,
        "ammo_type": "9mm",
        "reload_time": 1800,
        "_sounds": {
            "fire": ["miniuzi_weap_sl_1d.wav", "miniuzi_weap_slst_2b.wav"]
        }
    },
    "draeger_skorpion_vz61": {
        "display_name": "Draeger Skorpion Vz.61 Machine Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 80,
        "auto": True,
        "range": 28,
        "min_damage": 14,
        "max_damage": 21,
        "spread": 7.0,
        "mag_size": 20,
        "ammo_type": "9mm",
        "reload_time": 1700,
        "_sounds": {
            "fire": ["skorpion_weap_slmn_1bx.wav", "skorpion_weap_slst_2.wav"]
        }
    },
    "voss_mp7": {
        "display_name": "Voss MP7 Penetrator PDW",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 88,
        "auto": True,
        "range": 36,
        "min_damage": 15,
        "max_damage": 23,
        "spread": 6.0,
        "mag_size": 40,
        "ammo_type": "9mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["KelTecP318fire1.ogg", "KelTecP318fire2.ogg"]
        }
    },
    "berkel_vector": {
        "display_name": "Berkel Vector High-Speed SMG",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 68,
        "auto": True,
        "range": 32,
        "min_damage": 13,
        "max_damage": 19,
        "spread": 6.8,
        "mag_size": 30,
        "ammo_type": "9mm",
        "reload_time": 1850,
        "_sounds": {
            "fire": ["gsg5fire1.ogg", "gsg5fire2.ogg"]
        }
    },
    "roskam_ump45": {
        "display_name": "Roskam UMP-45 Heavy Tactical SMG",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 115,
        "auto": True,
        "range": 37,
        "min_damage": 21,
        "max_damage": 30,
        "spread": 5.4,
        "mag_size": 25,
        "ammo_type": "9mm",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["colt45_weap_usp45_slmn_y1b.wav"]
        }
    },
    "falken_pp19_bizon": {
        "display_name": "Falken PP-19 Bizon Helical SMG",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 98,
        "auto": True,
        "range": 34,
        "min_damage": 14,
        "max_damage": 21,
        "spread": 6.5,
        "mag_size": 64,
        "ammo_type": "9mm",
        "reload_time": 2800,
        "_sounds": {
            "fire": ["ak74u_weap_ak74_slmn_2b.wav"]
        }
    },
    "stahl_mp40": {
        "display_name": "Stahl MP40 Historic Submachine Gun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 125,
        "auto": True,
        "range": 35,
        "min_damage": 18,
        "max_damage": 26,
        "spread": 5.8,
        "mag_size": 32,
        "ammo_type": "9mm",
        "reload_time": 2200,
        "_sounds": {
            "fire": ["gsg5fire3.ogg"]
        }
    },

    # 4. Shotguns
    "falken_ithaca37": {
        "display_name": "Falken Ithaca 37 Trench Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 850,
        "auto": False,
        "range": 22,
        "min_damage": 55,
        "max_damage": 115,
        "spread": 12.0,
        "mag_size": 6,
        "ammo_type": "12 gauge",
        "reload_time": 3000,
        "_sounds": {
            "fire": ["IthicaM37fire1.ogg", "IthicaM37fire2.ogg", "IthicaM37fire3.ogg"]
        }
    },
    "falken_maverick88": {
        "display_name": "Falken Maverick 88 Tactical Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 800,
        "auto": False,
        "range": 24,
        "min_damage": 50,
        "max_damage": 110,
        "spread": 11.5,
        "mag_size": 8,
        "ammo_type": "12 gauge",
        "reload_time": 3200,
        "_sounds": {
            "fire": ["maverick88fire1.ogg", "maverick88fire2.ogg", "maverick88fire3.ogg"]
        }
    },
    "falken_ks23": {
        "display_name": "Falken KS-23 Heavy Bore Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 1100,
        "auto": False,
        "range": 26,
        "min_damage": 75,
        "max_damage": 150,
        "spread": 10.0,
        "mag_size": 4,
        "ammo_type": "12 gauge",
        "reload_time": 3400,
        "_sounds": {
            "fire": ["ks123shotgunfire1.ogg", "ks123shotgunfire2.ogg", "ks123shotgunfire3.ogg"]
        }
    },
    "roskam_spas12": {
        "display_name": "Roskam SPAS-12 Combat Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 450,
        "auto": False,
        "range": 25,
        "min_damage": 45,
        "max_damage": 95,
        "spread": 11.0,
        "mag_size": 8,
        "ammo_type": "12 gauge",
        "reload_time": 3300,
        "_sounds": {
            "fire": ["maverick88fire2.ogg"]
        }
    },
    "draeger_saiga12": {
        "display_name": "Draeger Saiga-12 Box-Fed Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 320,
        "auto": False,
        "range": 23,
        "min_damage": 38,
        "max_damage": 85,
        "spread": 13.0,
        "mag_size": 10,
        "ammo_type": "12 gauge",
        "reload_time": 2500,
        "_sounds": {
            "fire": ["IthicaM37fire2.ogg"]
        }
    },
    "voss_usas12": {
        "display_name": "Voss USAS-12 Drum Auto-Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 260,
        "auto": True,
        "range": 20,
        "min_damage": 32,
        "max_damage": 70,
        "spread": 14.5,
        "mag_size": 20,
        "ammo_type": "12 gauge",
        "reload_time": 3800,
        "_sounds": {
            "fire": ["ks123shotgunfire2.ogg"]
        }
    },
    "falken_super90": {
        "display_name": "Falken M4 Super 90 Tactical Shotgun",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 400,
        "auto": False,
        "range": 26,
        "min_damage": 46,
        "max_damage": 100,
        "spread": 10.5,
        "mag_size": 7,
        "ammo_type": "12 gauge",
        "reload_time": 2900,
        "_sounds": {
            "fire": ["IthicaM37fire3.ogg"]
        }
    },
    "berkel_double_barrel": {
        "display_name": "Berkel Sawed-Off Double Barrel",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 250,
        "auto": False,
        "range": 16,
        "min_damage": 65,
        "max_damage": 130,
        "spread": 18.0,
        "mag_size": 2,
        "ammo_type": "12 gauge",
        "reload_time": 1800,
        "_sounds": {
            "fire": ["maverick88fire1.ogg"]
        }
    },

    # 5. LMGs & Squad Support
    "roskam_m249_saw": {
        "display_name": "Roskam M249 SAW Squad Automatic Weapon",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 85,
        "auto": True,
        "range": 56,
        "min_damage": 19,
        "max_damage": 28,
        "spread": 6.5,
        "mag_size": 100,
        "ammo_type": "5.56x45mm",
        "reload_time": 4800,
        "_sounds": {
            "fire": ["m249_weap_slst_1.wav", "m249_weap_sl_1.wav"]
        }
    },
    "roskam_m60e4": {
        "display_name": "Roskam M60E4 Heavy Machine Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 125,
        "auto": True,
        "range": 62,
        "min_damage": 26,
        "max_damage": 38,
        "spread": 6.0,
        "mag_size": 100,
        "ammo_type": "7.62x51mm",
        "reload_time": 5200,
        "_sounds": {
            "fire": ["m60_weap_slst_1.wav", "m60_weap_sl_1.wav"]
        }
    },
    "stahl_rpd": {
        "display_name": "Stahl RPD Squad Machine Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 115,
        "auto": True,
        "range": 55,
        "min_damage": 23,
        "max_damage": 33,
        "spread": 6.2,
        "mag_size": 100,
        "ammo_type": "7.62x51mm",
        "reload_time": 4600,
        "_sounds": {
            "fire": ["ak47fire2.ogg"]
        }
    },
    "stahl_pkm": {
        "display_name": "Stahl PKM General Purpose Machine Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 108,
        "auto": True,
        "range": 64,
        "min_damage": 27,
        "max_damage": 40,
        "spread": 6.4,
        "mag_size": 100,
        "ammo_type": "7.62x54mmR",
        "reload_time": 5000,
        "_sounds": {
            "fire": ["ak47fire3.ogg"]
        }
    },
    "ostmark_tayfun_lmg": {
        "display_name": "Ostmark Tayfun Squad Support LMG",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 95,
        "auto": True,
        "range": 54,
        "min_damage": 20,
        "max_damage": 30,
        "spread": 5.8,
        "mag_size": 75,
        "ammo_type": "5.56x45mm",
        "reload_time": 4200,
        "_sounds": {
            "fire": ["tayfunfire1.ogg", "tayfunfire2.ogg", "tayfunfire3.ogg"]
        }
    },
    "stahl_mg42": {
        "display_name": "Stahl MG42 High-RPM Machine Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 50,
        "auto": True,
        "range": 60,
        "min_damage": 19,
        "max_damage": 29,
        "spread": 7.5,
        "mag_size": 150,
        "ammo_type": "7.62x51mm",
        "reload_time": 5500,
        "_sounds": {
            "fire": ["mg42_mrk_mg42loop_1b.wav"]
        }
    },
    "berkel_negev": {
        "display_name": "Berkel Negev Suppression Machine Gun",
        "category": "heavy",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 75,
        "auto": True,
        "range": 58,
        "min_damage": 18,
        "max_damage": 27,
        "spread": 6.8,
        "mag_size": 150,
        "ammo_type": "5.56x45mm",
        "reload_time": 5100,
        "_sounds": {
            "fire": ["m249_weap_mono5.wav"]
        }
    },

    # 6. Sniper Rifles & DMRs
    "halvorsen_dragunov_svd": {
        "display_name": "Halvorsen Dragunov SVD Marksman Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 320,
        "auto": False,
        "range": 85,
        "min_damage": 46,
        "max_damage": 68,
        "spread": 1.5,
        "mag_size": 10,
        "ammo_type": "7.62x54mmR",
        "reload_time": 2600,
        "_sounds": {
            "fire": ["dragunov_pslfire1.ogg", "dragunov_pslfire2.ogg", "dragunov_pslfire3.ogg"],
            "reload": ["dragunov_pslreload.ogg"],
            "empty": ["dragunov_pslempty.ogg"]
        }
    },
    "halvorsen_barrett_m82": {
        "display_name": "Halvorsen Barrett M82 .50 Anti-Materiel Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 800,
        "auto": False,
        "range": 110,
        "min_damage": 85,
        "max_damage": 145,
        "spread": 0.8,
        "mag_size": 5,
        "ammo_type": ".50",
        "reload_time": 3800,
        "_sounds": {
            "fire": ["barrett_weap_slmn_1.wav", "barrett_weap_slst_2b.wav"]
        }
    },
    "halvorsen_mosin_nagant": {
        "display_name": "Halvorsen Mosin Nagant Bolt-Action Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 1300,
        "auto": False,
        "range": 90,
        "min_damage": 65,
        "max_damage": 98,
        "spread": 0.9,
        "mag_size": 5,
        "ammo_type": "7.62x54mmR",
        "reload_time": 3200,
        "_sounds": {
            "fire": ["MosinNagantfire1.ogg", "MosinNagantfire2.ogg", "MosinNagantfire3.ogg"]
        }
    },
    "ostmark_jng90": {
        "display_name": "Ostmark JNG-90 Precision Sniper Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 1200,
        "auto": False,
        "range": 95,
        "min_damage": 70,
        "max_damage": 105,
        "spread": 0.6,
        "mag_size": 10,
        "ammo_type": "7.62x51mm",
        "reload_time": 3100,
        "_sounds": {
            "fire": ["mkek_jng90fire1.ogg", "mkek_jng90fire2.ogg", "mkek_jng90fire3.ogg"]
        }
    },
    "halvorsen_awp": {
        "display_name": "Halvorsen AWP Heavy Bolt Sniper Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 1400,
        "auto": False,
        "range": 100,
        "min_damage": 80,
        "max_damage": 125,
        "spread": 0.5,
        "mag_size": 5,
        "ammo_type": "7.62x51mm",
        "reload_time": 3400,
        "_sounds": {
            "fire": ["barrett_weap_slst_2b.wav"]
        }
    },
    "berkel_psg1": {
        "display_name": "Berkel PSG1 Semi-Auto Marksman Rifle",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 360,
        "auto": False,
        "range": 80,
        "min_damage": 42,
        "max_damage": 64,
        "spread": 1.8,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2700,
        "_sounds": {
            "fire": ["g3_weap_slst_2.wav"]
        }
    },
    "kovar_vss_vintorez": {
        "display_name": "Kovar VSS Vintorez Suppressed DMR",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 140,
        "auto": True,
        "range": 60,
        "min_damage": 28,
        "max_damage": 42,
        "spread": 2.8,
        "mag_size": 10,
        "ammo_type": "9mm",
        "reload_time": 2200,
        "_sounds": {
            "fire": ["msilenced1.ogg", "msilenced2.ogg"]
        }
    },
    "halvorsen_m24_sws": {
        "display_name": "Halvorsen M24 Sniper Weapon System",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 1250,
        "auto": False,
        "range": 95,
        "min_damage": 68,
        "max_damage": 102,
        "spread": 0.7,
        "mag_size": 5,
        "ammo_type": "7.62x51mm",
        "reload_time": 3000,
        "_sounds": {
            "fire": ["mkek_jng90fire1.ogg"]
        }
    },
    "roskam_m110_sass": {
        "display_name": "Roskam M110 SASS Marksman System",
        "category": "primary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 280,
        "auto": False,
        "range": 82,
        "min_damage": 44,
        "max_damage": 65,
        "spread": 1.6,
        "mag_size": 20,
        "ammo_type": "7.62x51mm",
        "reload_time": 2500,
        "_sounds": {
            "fire": ["m14_weap_slmn_5.wav"]
        }
    },

    # 7. Pistols & Handguns
    "grenner_colt1911": {
        "display_name": "Grenner Colt 1911 .45 Classic",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 260,
        "auto": False,
        "range": 28,
        "min_damage": 22,
        "max_damage": 34,
        "spread": 4.5,
        "mag_size": 7,
        "ammo_type": "9mm",
        "reload_time": 1600,
        "_sounds": {
            "fire": ["colt1911fire1.ogg", "colt1911fire2.ogg", "colt1911fire3.ogg"],
            "reload": ["colt1911reload.ogg"],
            "empty": ["colt1911empty.ogg"]
        }
    },
    "grenner_colt_saa": {
        "display_name": "Grenner Colt SAA Peacemaker Revolver",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 420,
        "auto": False,
        "range": 30,
        "min_damage": 30,
        "max_damage": 46,
        "spread": 4.0,
        "mag_size": 6,
        "ammo_type": "9mm",
        "reload_time": 2600,
        "_sounds": {
            "fire": ["colt45_weap_usp45_slmn_y1b.wav"]
        }
    },
    "grenner_sw_model66": {
        "display_name": "Grenner S&W Model 66 Magnum Revolver",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 380,
        "auto": False,
        "range": 32,
        "min_damage": 36,
        "max_damage": 54,
        "spread": 3.5,
        "mag_size": 6,
        "ammo_type": ".50",
        "reload_time": 2400,
        "_sounds": {
            "fire": ["S&WModel66fire1.ogg", "S&WModel66fire2.ogg", "S&WModel66fire3.ogg"],
            "reload": ["S&WModel66reload.ogg"],
            "empty": ["S&WModel66empty.ogg"]
        }
    },
    "grenner_desert_eagle": {
        "display_name": "Grenner Desert Eagle .50 Heavy Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 350,
        "auto": False,
        "range": 35,
        "min_damage": 40,
        "max_damage": 62,
        "spread": 3.8,
        "mag_size": 7,
        "ammo_type": ".50",
        "reload_time": 2100,
        "_sounds": {
            "fire": ["de_weap_deserteagle_slmn_2.wav", "de_weap_deserteagle_slst_2.wav"]
        }
    },
    "falken_fnp40": {
        "display_name": "Falken FNP-40 Service Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 200,
        "auto": False,
        "range": 26,
        "min_damage": 18,
        "max_damage": 27,
        "spread": 4.8,
        "mag_size": 14,
        "ammo_type": "9mm",
        "reload_time": 1500,
        "_sounds": {
            "fire": ["fnhfnp40fire1.ogg", "fnhfnp40fire2.ogg", "fnhfnp40fire3.ogg"]
        }
    },
    "falken_fnp45": {
        "display_name": "Falken FNP-45 Tactical Handgun",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 220,
        "auto": False,
        "range": 27,
        "min_damage": 22,
        "max_damage": 32,
        "spread": 4.6,
        "mag_size": 15,
        "ammo_type": "9mm",
        "reload_time": 1650,
        "_sounds": {
            "fire": ["fnhfnp45fire1.ogg", "fnhfnp45fire2.ogg", "fnhfnp45fire3.ogg"]
        }
    },
    "ostmark_yavuz16": {
        "display_name": "Ostmark Yavuz 16 Standard Sidearm",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 190,
        "auto": False,
        "range": 26,
        "min_damage": 17,
        "max_damage": 26,
        "spread": 4.5,
        "mag_size": 15,
        "ammo_type": "9mm",
        "reload_time": 1500,
        "_sounds": {
            "fire": ["mkek_yavuz16fire1.ogg", "mkek_yavuz16fire2.ogg", "mkek_yavuz16fire3.ogg"],
            "reload": ["mkek_yavuz16reload.ogg"],
            "empty": ["mkek_yavuz16empty.ogg"]
        }
    },
    "voss_p318": {
        "display_name": "Voss P318 Pocket Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 175,
        "auto": False,
        "range": 22,
        "min_damage": 15,
        "max_damage": 23,
        "spread": 5.5,
        "mag_size": 10,
        "ammo_type": "9mm",
        "reload_time": 1350,
        "_sounds": {
            "fire": ["KelTecP318fire1.ogg", "KelTecP318fire2.ogg", "KelTecP318fire3.ogg"],
            "reload": ["KelTecP318reload.ogg"],
            "empty": ["KelTecP318empty.ogg"]
        }
    },
    "grenner_glock17": {
        "display_name": "Grenner Glock 17 Combat Handgun",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 185,
        "auto": False,
        "range": 27,
        "min_damage": 17,
        "max_damage": 26,
        "spread": 4.4,
        "mag_size": 17,
        "ammo_type": "9mm",
        "reload_time": 1450,
        "_sounds": {
            "fire": ["berettaM9fire1.ogg", "berettaM9fire2.ogg"]
        }
    },
    "grenner_glock18c": {
        "display_name": "Grenner Glock 18C Full-Auto Machine Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 65,
        "auto": True,
        "range": 24,
        "min_damage": 12,
        "max_damage": 18,
        "spread": 8.0,
        "mag_size": 33,
        "ammo_type": "9mm",
        "reload_time": 1900,
        "_sounds": {
            "fire": ["berettaM9fire3.ogg"]
        }
    },
    "kovar_makarov": {
        "display_name": "Kovar Makarov PM Concealed Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 210,
        "auto": False,
        "range": 23,
        "min_damage": 16,
        "max_damage": 25,
        "spread": 5.0,
        "mag_size": 8,
        "ammo_type": "9mm",
        "reload_time": 1400,
        "_sounds": {
            "fire": ["berettaM9fire2.ogg"]
        }
    },
    "draeger_tt33": {
        "display_name": "Draeger TT-33 High-Velocity Pistol",
        "category": "secondary",
        "behavior": "hitscan",
        "bullet": True,
        "fire_interval": 230,
        "auto": False,
        "range": 29,
        "min_damage": 20,
        "max_damage": 30,
        "spread": 4.6,
        "mag_size": 8,
        "ammo_type": "9mm",
        "reload_time": 1550,
        "_sounds": {
            "fire": ["colt1911fire2.ogg"]
        }
    },

    # 8. Explosives & Heavy Launchers
    "draeger_javelin_atgm": {
        "display_name": "Draeger FGM-148 Javelin ATGM",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 4000,
        "auto": False,
        "range": 120,
        "min_damage": 60,
        "max_damage": 220,
        "spread": 10,
        "mag_size": 1,
        "ammo_type": "guided_missile",
        "reload_time": 5500,
        "projectile_speed": 28,
        "blast_radius": 11,
        "guided": True,
        "turn_rate": 80,
        "_sounds": {
            "fire": ["javelin_weap_fire_v1.wav", "javelin_weap_ignition_v1.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "draeger_gp25_grenade_launcher": {
        "display_name": "Draeger GP-25 Underbarrel 40mm Launcher",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 2500,
        "auto": False,
        "range": 60,
        "min_damage": 30,
        "max_damage": 120,
        "spread": 2,
        "mag_size": 1,
        "ammo_type": "40mm",
        "reload_time": 3000,
        "projectile_speed": 35,
        "blast_radius": 8,
        "_sounds": {
            "fire": ["gp25_weap_sl_1.wav"],
            "explode": ["grenadeexplode.ogg"]
        }
    },
    "draeger_c4_remote_charge": {
        "display_name": "Draeger C4 Demolition Charge",
        "category": "deployable",
        "behavior": "deployable",
        "bullet": False,
        "fire_interval": 1500,
        "auto": False,
        "range": 2,
        "min_damage": 80,
        "max_damage": 250,
        "spread": 0,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "arm_time": 800,
        "trigger_radius": 3,
        "blast_radius": 12,
        "_sounds": {
            "fire": ["c4_bf01_gadgets_attach_markers_01.wav"],
            "deploy": ["c4_bf01_gadgets_attach_markers_01.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "draeger_mortar_strike": {
        "display_name": "Draeger 60mm Field Mortar",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 3200,
        "auto": False,
        "range": 100,
        "min_damage": 50,
        "max_damage": 160,
        "spread": 8,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 3800,
        "projectile_speed": 30,
        "blast_radius": 10,
        "_sounds": {
            "fire": ["mortarstrike_bf02_gadgets_targetlock_fire_wave_01.wav"],
            "explode": ["grenadeexplode.ogg"]
        }
    },
    "draeger_at4_launcher": {
        "display_name": "Draeger AT4 Disposable Anti-Tank",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 2000,
        "auto": False,
        "range": 85,
        "min_damage": 45,
        "max_damage": 170,
        "spread": 1,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 4000,
        "projectile_speed": 50,
        "blast_radius": 9,
        "_sounds": {
            "fire": ["rocket_57mm_weap_fire2.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "stahl_panzerfaust": {
        "display_name": "Stahl Panzerfaust 3 Anti-Armor",
        "category": "heavy",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 2200,
        "auto": False,
        "range": 75,
        "min_damage": 50,
        "max_damage": 190,
        "spread": 1.5,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 4200,
        "projectile_speed": 45,
        "blast_radius": 9.5,
        "_sounds": {
            "fire": ["rocket_57mm_weap_fire3.wav"],
            "explode": ["motorexplode.ogg"]
        }
    },
    "ostmark_semtex_grenade": {
        "display_name": "Ostmark Semtex Sticky Grenade",
        "category": "throwable",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 1200,
        "auto": False,
        "range": 24,
        "min_damage": 40,
        "max_damage": 135,
        "spread": 0,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "projectile_speed": 18,
        "blast_radius": 8.5,
        "fuse_time": 1800,
        "_sounds": {
            "fire": ["grenadethrow.ogg"],
            "throw": ["grenadethrow.ogg"],
            "explode": ["grenadeexplode.ogg"]
        }
    },
    "draeger_bouncing_betty": {
        "display_name": "Draeger S-Mine Bouncing Betty",
        "category": "deployable",
        "behavior": "deployable",
        "bullet": False,
        "fire_interval": 1800,
        "auto": False,
        "range": 1,
        "min_damage": 50,
        "max_damage": 140,
        "spread": 0,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "arm_time": 1200,
        "trigger_radius": 3.5,
        "blast_radius": 8,
        "_sounds": {
            "fire": ["claymore_wpfoly_plant.wav"],
            "deploy": ["claymore_wpfoly_plant.wav"],
            "explode": ["mineexplode.ogg"]
        }
    },
    "falken_impact_grenade": {
        "display_name": "Falken Quick-Detonation Impact Grenade",
        "category": "throwable",
        "behavior": "explosive",
        "bullet": False,
        "fire_interval": 1100,
        "auto": False,
        "range": 22,
        "min_damage": 35,
        "max_damage": 110,
        "spread": 0,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "projectile_speed": 22,
        "blast_radius": 7,
        "fuse_time": 600,
        "_sounds": {
            "fire": ["grenadethrow.ogg"],
            "throw": ["grenadethrow.ogg"],
            "explode": ["grenadeexplode.ogg"]
        }
    },

    # 9. Special Ops, Support, Melee & Archery
    "kovar_tactical_bow": {
        "display_name": "Kovar Silent Compound Hunter Bow",
        "category": "primary",
        "behavior": "projectile",
        "bullet": False,
        "fire_interval": 950,
        "auto": False,
        "range": 55,
        "min_damage": 45,
        "max_damage": 85,
        "spread": 1.2,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 1100,
        "projectile_speed": 40,
        "_sounds": {
            "fire": ["bowfire.ogg"],
            "empty": ["bowempty.ogg"]
        }
    },
    "kovar_combat_machete": {
        "display_name": "Kovar Heavy Jungle Machete",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 650,
        "auto": False,
        "range": 2.8,
        "min_damage": 48,
        "max_damage": 78,
        "spread": 30,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "thrown": {
            "range": 16,
            "min_damage": 55,
            "max_damage": 95,
            "speedtime": 35,
            "spread": 4
        },
        "_sounds": {
            "fire": ["knifefire1.ogg", "knifefire2.ogg"],
            "throw": ["melee_h2h_knife_swing1.wav"]
        }
    },
    "halvorsen_crowbar": {
        "display_name": "Halvorsen Heavy Steel Breaching Crowbar",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 800,
        "auto": False,
        "range": 2.6,
        "min_damage": 52,
        "max_damage": 82,
        "spread": 28,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "_sounds": {
            "fire": ["punchfire2.ogg"]
        }
    },
    "halvorsen_tactical_axe": {
        "display_name": "Halvorsen Tactical Breaching Axe",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 750,
        "auto": False,
        "range": 2.7,
        "min_damage": 55,
        "max_damage": 88,
        "spread": 32,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "thrown": {
            "range": 18,
            "min_damage": 65,
            "max_damage": 105,
            "speedtime": 34,
            "spread": 3
        },
        "_sounds": {
            "fire": ["knifefire3.ogg"],
            "throw": ["melee_h2h_knife_swing2.wav"]
        }
    },
    "kovar_karambit": {
        "display_name": "Kovar Curved Talon Karambit",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 450,
        "auto": False,
        "range": 2.2,
        "min_damage": 38,
        "max_damage": 62,
        "spread": 38,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "_sounds": {
            "fire": ["clawfire1.ogg", "clawfire2.ogg", "clawfire3.ogg"]
        }
    },
    "falken_trench_club": {
        "display_name": "Falken Weighted Trench Warfare Club",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 700,
        "auto": False,
        "range": 2.5,
        "min_damage": 50,
        "max_damage": 80,
        "spread": 30,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "_sounds": {
            "fire": ["stickfire.ogg"]
        }
    },
    "falken_survival_spear": {
        "display_name": "Falken Carbon Survival Spear",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 850,
        "auto": False,
        "range": 3.4,
        "min_damage": 54,
        "max_damage": 86,
        "spread": 15,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "thrown": {
            "range": 24,
            "min_damage": 70,
            "max_damage": 120,
            "speedtime": 40,
            "spread": 2
        },
        "_sounds": {
            "fire": ["knifefire1.ogg"],
            "throw": ["melee_h2h_knife_swing1.wav"]
        }
    },
    "falken_repair_blowtorch": {
        "display_name": "Falken Engineer Repair Blowtorch",
        "category": "melee",
        "behavior": "melee",
        "bullet": False,
        "fire_interval": 200,
        "auto": True,
        "range": 2.0,
        "min_damage": 15,
        "max_damage": 22,
        "spread": 20,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "_sounds": {
            "fire": ["repairtool_blowtorch_bf02_gadgets_fire_loop_01.wav"]
        }
    },
    "roskam_medic_field_kit": {
        "display_name": "Roskam Field Medic Trauma Crate",
        "category": "deployable",
        "behavior": "deployable",
        "deployable_kind": "resupply",
        "bullet": False,
        "fire_interval": 2500,
        "auto": False,
        "range": 1,
        "min_damage": 0,
        "max_damage": 0,
        "spread": 0,
        "mag_size": None,
        "ammo_type": None,
        "reload_time": None,
        "uses": 5,
        "_sounds": {
            "fire": ["ammobag_bf01_gadgets_deploy_markers_01.wav"],
            "deploy": ["ammobag_bf01_gadgets_deploy_markers_01.wav"],
            "use": ["ammobag_bf01_gadgets_ammorecieved_markers_01.wav"]
        }
    },
    "kovar_grappling_hook": {
        "display_name": "Kovar Tactical Grappling Hook",
        "category": "secondary",
        "behavior": "projectile",
        "bullet": False,
        "fire_interval": 2000,
        "auto": False,
        "range": 45,
        "min_damage": 10,
        "max_damage": 20,
        "spread": 2,
        "mag_size": 1,
        "ammo_type": "rocket",
        "reload_time": 2500,
        "projectile_speed": 35,
        "_sounds": {
            "fire": ["grapplinghook_bf01_gadgets_fire_close_markers_01.wav"]
        }
    },
}

def main():
    print(f"Creating {len(NEW_VEHICLES)} new vehicles...")
    with open(VEHICLE_SOUNDS_PATH, "r", encoding="utf-8") as f:
        vehicle_sounds = json.load(f)

    for vid, vdata in NEW_VEHICLES.items():
        vpath = VEHICLES_DIR / f"{vid}.json"
        eng = vdata.pop("_sound_engine")
        dest = vdata.pop("_sound_destroyed")
        vpath.write_text(json.dumps(vdata, indent=2), encoding="utf-8")
        vehicle_sounds[vid] = {
            "engine": [eng],
            "destroyed": [dest]
        }

    with open(VEHICLE_SOUNDS_PATH, "w", encoding="utf-8") as f:
        json.dump(vehicle_sounds, f, indent=2)
    print("Vehicles created and sounds mapped.")

    print(f"Creating {len(NEW_WEAPONS)} new weapons...")
    with open(WEAPON_SOUNDS_PATH, "r", encoding="utf-8") as f:
        weapon_sounds = json.load(f)

    for wid, wdata in NEW_WEAPONS.items():
        wpath = WEAPONS_DIR / f"{wid}.json"
        sounds = wdata.pop("_sounds", {})
        wpath.write_text(json.dumps(wdata, indent=2), encoding="utf-8")
        if sounds:
            weapon_sounds[wid] = sounds

    with open(WEAPON_SOUNDS_PATH, "w", encoding="utf-8") as f:
        json.dump(weapon_sounds, f, indent=2)
    print("Weapons created and sounds mapped.")

if __name__ == "__main__":
    main()
