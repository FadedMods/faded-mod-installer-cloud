#!/usr/bin/env python3
"""Validate shared manifest metadata and quarantine known unsafe releases."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable
from urllib.parse import urlsplit


PROJECT_ROOT = Path(__file__).resolve().parents[1]
MANIFEST_PATHS = (
    PROJECT_ROOT / "manifest.json",
    PROJECT_ROOT / "manifests" / "faded-realms.json",
)
FADED_REALMS_MANIFEST = PROJECT_ROOT / "manifests" / "faded-realms.json"
# Live Faded Realms dedicated-server Mods= pack (Season 3 rebuild 2026-11-15; Knox Reborn Lite removed 2026-11-21; Character Creator removed 2026-11-22, re-added at 2.7.4 the same day). The installer Faded Realms
# catalog must match this set exactly. Do not add a catalog-only extra.
FADED_REALMS_LIVE_MOD_IDS = frozenset(
    {
        "ArmorPK",
        "ArmorPk2",
        "Authentic Z - Current",
        "BlanketsFade",
        "BuckShotRoulette",
        "BuildcraftReborn",
        "CATConstruction",
        "CharacterCreator",
        "ChocoboGo",
        "CommonSenseRebornTest",
        "CSR_ClearviewGPS",
        "Deadflow",
        "EchoesOfHumanity",
        "FadedAdvancedMedical",
        "FadedArsenalDeadCountyMunitions",
        "FadedDepths",
        "FadedFarmingFishingReborn",
        "FadedFeastcraft",
        "FadedFieldOperations",
        "FadedHuntersCalling",
        "FadedJavaLoaderBridge",
        "FadedLegendaryKit",
        "FadedLocomotion",
        "FadedOriginsOccupationsTraits",
        "FadedPerformanceEvolution",
        "FadedsClearViewUI",
        "FadedsErrorDetected",
        "FadedSkies",
        "FadedsRideOrRot",
        "FadedsTheHive",
        "FadedTacticalOperationsCenter",
        "FadedTradeNetwork",
        "FadedVehiclesReborn",
        "groundWorks",
        "ItsATrap",
        "Just2Faded",
        "KnoxNetOS",
        "LastReinsOfKnox",
        "LifestyleHobbies",
        "MilitaryVehiclesReborn",
        "ModernEVs",
        "MPChronoController",
        "MyOnlyFriend",
        "NeverSurviveAlone",
        "OnTheMove",
        "ParentsJournal",
        "ProjectFadedCar",
        "ProximityAutoRead",
        "PZOptimized",
        "RVsReborn",
        "SalvagedFuelRecoveryStation",
        "SentryNet",
        "SkillBookExpansionB42",
        "SolarNeverFaded",
        "SpnOpenCloth",
        "SpongiesFadedClothing_B42Port",
        "TempControl",
        "ThePathLessTraveled",
        "ThePriceWePay",
        "TheYoungDiedToo",
        "VehiclesByFaded",
        "WaterExpanded",
    }
)
PFC_ID = "ProjectFadedCar"
CSR_OPTIONAL_FJL_IDS = frozenset({"CommonSenseReborn", "CommonSenseRebornTest"})
SYNCHRONIZED_RELEASE_IDS = (
    "CharacterCreator",
    "ItsATrap",
    "NeverSurviveAlone",
    "BuckShotRoulette",
    "FadedJavaLoaderBridge",
    "PZOptimized",
)
SHARED_RELEASE_FIELDS = (
    "version",
    "description",
    "updated_at",
    "download_url",
    "download_parts",
    "zip_name",
    "size_bytes",
    "sha256",
    "uncompressed_size_bytes",
    "required_free_bytes",
)
QUARANTINED_VERSION = "2.1.0"
QUARANTINED_SHA256 = "07927e0a8a470699a5b593516128e52294680f7e87093c2f6920317307fba631"
QUARANTINED_URL = (
    "https://github.com/FadedMods/faded-mod-installer-cloud/releases/download/"
    "mod-assets-2026-08-26-project-faded-car-2.1.0/ProjectFadedCar-v2.1.0.zip"
)
QUARANTINED_ZIP_NAME = "ProjectFadedCar-v2.1.0.zip"
NONPORTABLE_ARCHIVE_SHA256S = frozenset(
    {
        # Windows ZipArchive wrote backslashes into both ZIP filename indexes.
        "626333c10c4f4e0ae5b85805f610e746394bee213472adb33bced23bb5234361",
        "db1fe13f17d8ec2cc445b0976b90198235287f98e6d15b733dc504900170a3a8",
        "1cc23f0558909f31d6cd68bf4eef167defc35661568205daacf2daea0a07e922",
        "060acbccc8f57dcd19a22bb57ff997930cf3fcd76c919d4f8f1b000a71a52729",
    }
)
DUPLICATE_MOD_INFO_SHA256S = frozenset(
    {
        # CAT Construction 0.2.0 shipped CATConstruction/mod.info alongside
        # CATConstruction/42/mod.info; find_single_mod_folder rejects both.
        "19cccaa4814bd648d735844d93f85b9194b5d3f059527e3f01830a6dc898adfd",
    }
)
JAVA_PLUGIN_FIELDS = (
    "minimumJavaLoaderVersion",
    "javaEnvironment",
    "javaPluginId",
    "javaPluginVersion",
    "javaPluginMode",
)


def _download_entries(mod: dict[str, Any]) -> Iterable[dict[str, Any]]:
    yield mod
    parts = mod.get("download_parts")
    if isinstance(parts, list):
        yield from (part for part in parts if isinstance(part, dict))


def _download_errors(mod: dict[str, Any]) -> Iterable[str]:
    """Check the installer download contract before a bad part breaks refresh."""
    parts = mod.get("download_parts")
    standalone = str(mod.get("javaPluginMode", "")).strip().upper() == "STANDALONE"
    if parts is not None:
        if standalone:
            yield "standalone Java plugins cannot use download_parts"
            return
        if not isinstance(parts, list) or not parts:
            yield "download_parts must be a non-empty array"
            return

    names: set[str] = set()
    extension = ".jar" if standalone else ".zip"
    requires_java = mod.get("requiresJavaLoader") is True
    for index, entry in enumerate(parts if parts is not None else [mod], start=1):
        # Use the same one-based part numbers as the installer's diagnostics.
        prefix = f"download_parts[{index}]." if parts is not None else ""
        if not isinstance(entry, dict):
            yield f"download_parts[{index}] must be an object"
            continue

        url = entry.get("download_url")
        try:
            parsed = urlsplit(url.strip() if isinstance(url, str) else "")
            valid_url = parsed.scheme in {"http", "https"} and parsed.hostname
        except ValueError:
            valid_url = False
        if not valid_url:
            yield f"{prefix}download_url must be an HTTP or HTTPS URL"

        name = entry.get("zip_name")
        name = name.strip().casefold() if isinstance(name, str) else ""
        if not name.endswith(extension):
            yield f"{prefix}zip_name must end in {extension}"
        elif name in names:
            yield f"{prefix}zip_name duplicates {name}"
        names.add(name)

        digest = entry.get("sha256")
        if requires_java or digest not in (None, ""):
            if not isinstance(digest, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
                yield f"{prefix}sha256 must contain 64 hexadecimal characters"
        size = entry.get("size_bytes")
        if requires_java or size not in (None, ""):
            if type(size) is not int or size <= 0:
                yield f"{prefix}size_bytes must be a positive integer"


def validate_manifests(paths: Iterable[Path]) -> list[str]:
    paths = tuple(paths)
    errors: list[str] = []
    pfc_entries: list[tuple[Path, dict[str, Any]]] = []
    synchronized_entries: dict[str, list[tuple[Path, dict[str, Any]]]] = {
        mod_id: [] for mod_id in SYNCHRONIZED_RELEASE_IDS
    }

    for path in paths:
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            errors.append(f"{path}: cannot load manifest: {exc}")
            continue

        mods = document.get("mods") if isinstance(document, dict) else None
        if not isinstance(mods, list):
            errors.append(f"{path}: root mods must be a list")
            continue

        for mod in (entry for entry in mods if isinstance(entry, dict)):
            mod_id = str(mod.get("id") or "")
            for message in _download_errors(mod):
                errors.append(f"{path}: {mod_id or '<missing id>'} {message}")
            populated_java_fields = [
                field
                for field in JAVA_PLUGIN_FIELDS
                if str(mod.get(field) or "").strip()
            ]
            if populated_java_fields and mod.get("requiresJavaLoader") is not True:
                errors.append(
                    f"{path}: {mod.get('id') or '<missing id>'} includes "
                    f"{', '.join(populated_java_fields)} but requiresJavaLoader is not true; "
                    "legacy installer clients reject the entire catalog"
                )

            if mod_id in CSR_OPTIONAL_FJL_IDS and mod.get("requiresJavaLoader") is not False:
                errors.append(
                    f"{path}: {mod_id} must keep requiresJavaLoader explicitly false; "
                    "CSR runs without FJL and its bundled hybrid plugin is optional"
                )

            for download in _download_entries(mod):
                sha256 = str(download.get("sha256", "")).casefold()
                if sha256 in NONPORTABLE_ARCHIVE_SHA256S:
                    errors.append(
                        f"{path}: {mod.get('id') or '<missing id>'} references a quarantined "
                        "Windows-path ZIP that cannot be extracted normally on Linux"
                    )
                if sha256 in DUPLICATE_MOD_INFO_SHA256S:
                    errors.append(
                        f"{path}: {mod.get('id') or '<missing id>'} references a quarantined "
                        "ZIP that carries more than one mod.info; the installer cannot prepare it"
                    )

        pfc_matches = [mod for mod in mods if isinstance(mod, dict) and mod.get("id") == PFC_ID]
        if len(pfc_matches) != 1:
            errors.append(f"{path}: expected exactly one {PFC_ID} entry, found {len(pfc_matches)}")
        else:
            pfc_mod = pfc_matches[0]
            pfc_entries.append((path, pfc_mod))
            if str(pfc_mod.get("version", "")) == QUARANTINED_VERSION:
                errors.append(f"{path}: {PFC_ID} version {QUARANTINED_VERSION} is quarantined")

            for download in _download_entries(pfc_mod):
                sha256 = str(download.get("sha256", "")).casefold()
                url = str(download.get("download_url", ""))
                zip_name = str(download.get("zip_name", ""))
                if sha256 == QUARANTINED_SHA256:
                    errors.append(f"{path}: quarantined {PFC_ID} 2.1.0 SHA-256 is present")
                if url == QUARANTINED_URL:
                    errors.append(f"{path}: quarantined {PFC_ID} 2.1.0 URL is present")
                if zip_name.casefold() == QUARANTINED_ZIP_NAME.casefold():
                    errors.append(f"{path}: quarantined {PFC_ID} 2.1.0 ZIP name is present")

        is_faded_realms = path.resolve() == FADED_REALMS_MANIFEST.resolve()
        for mod_id in SYNCHRONIZED_RELEASE_IDS:
            matches = [mod for mod in mods if isinstance(mod, dict) and mod.get("id") == mod_id]
            if is_faded_realms and not matches and mod_id not in FADED_REALMS_LIVE_MOD_IDS:
                # Not part of the live Faded Realms pack, so there is nothing to keep in sync.
                continue
            if len(matches) != 1:
                errors.append(f"{path}: expected exactly one {mod_id} entry, found {len(matches)}")
            else:
                synchronized_entries[mod_id].append((path, matches[0]))

        if path.resolve() == FADED_REALMS_MANIFEST.resolve():
            catalog_ids = [str(mod.get("id") or "") for mod in mods if isinstance(mod, dict)]
            catalog_set = set(catalog_ids)
            if len(catalog_ids) != len(catalog_set):
                errors.append(f"{path}: Faded Realms catalog has duplicate ids")
            extra = sorted(catalog_set - FADED_REALMS_LIVE_MOD_IDS)
            missing = sorted(FADED_REALMS_LIVE_MOD_IDS - catalog_set)
            if extra or missing:
                details: list[str] = []
                if extra:
                    details.append("extra " + ", ".join(extra))
                if missing:
                    details.append("missing " + ", ".join(missing))
                errors.append(
                    f"{path}: Faded Realms catalog must match the live server "
                    f"Mods= pack ({len(FADED_REALMS_LIVE_MOD_IDS)} ids); "
                    + "; ".join(details)
                )

    if len(pfc_entries) == len(paths) and pfc_entries:
        canonical_path, canonical_entry = pfc_entries[0]
        for path, entry in pfc_entries[1:]:
            if entry != canonical_entry:
                errors.append(
                    f"{path}: {PFC_ID} metadata differs from {canonical_path}; "
                    "Main and Faded Realms must be updated together"
                )

    for mod_id, entries in synchronized_entries.items():
        if len(entries) != len(paths) or not entries:
            continue
        canonical_path, canonical_entry = entries[0]
        for path, entry in entries[1:]:
            differing_fields = [
                field
                for field in SHARED_RELEASE_FIELDS
                if entry.get(field) != canonical_entry.get(field)
            ]
            if differing_fields:
                errors.append(
                    f"{path}: {mod_id} release metadata differs from {canonical_path} "
                    f"for {', '.join(differing_fields)}; Main and Faded Realms "
                    "must be updated together"
                )

    return errors


def main() -> int:
    errors = validate_manifests(MANIFEST_PATHS)
    if errors:
        print(f"Manifest safety validation FAILED ({len(errors)} issue(s)):")
        for error in errors:
            print(f" - {error}")
        return 1
    print(
        "Manifest safety validation passed; ProjectFadedCar metadata is synchronized "
        "and 2.1.0 is quarantined; CSR keeps FJL optional; known Windows-path ZIPs "
        "are quarantined; shared release metadata is synchronized; Faded Realms "
        "catalog matches the live server Mods= pack."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
