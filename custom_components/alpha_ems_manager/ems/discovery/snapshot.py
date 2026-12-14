"""Immutable input snapshot of the Home Assistant registries and states."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ConfigEntrySnap:
    entry_id: str
    domain: str
    title: str = ""


@dataclass(frozen=True)
class AreaSnap:
    area_id: str
    name: str = ""


@dataclass(frozen=True)
class DeviceSnap:
    device_id: str
    name: str = ""
    manufacturer: str | None = None
    model: str | None = None
    config_entry_ids: tuple[str, ...] = ()
    sw_version: str | None = None
    via_device_id: str | None = None
    area_id: str | None = None
    hw_version: str | None = None
    entry_type: str | None = None
    # The name the user gave the device (`name` prefers it when set).
    name_by_user: str | None = None


@dataclass(frozen=True)
class EntitySnap:
    entity_id: str
    platform: str = ""
    device_id: str | None = None
    device_class: str | None = None
    unit: str | None = None
    original_name: str | None = None
    state_class: str | None = None
    disabled: bool = False
    domain: str = ""
    original_device_class: str | None = None
    entity_category: str | None = None
    translation_key: str | None = None
    hidden: bool = False
    config_entry_id: str | None = None
    # Registry capabilities as sorted (key, value) pairs (hashable).
    capabilities: tuple[tuple[str, object], ...] = ()
    area_id: str | None = None
    unique_id: str | None = None
    config_entry_id: str | None = None
    has_entity_name: bool | None = None
    name: str | None = None


@dataclass(frozen=True)
class StateSnap:
    entity_id: str
    state: str = ""
    # Attributes as sorted (key, value) pairs so the snapshot stays hashable.
    attributes: tuple[tuple[str, object], ...] = ()


@dataclass(frozen=True)
class RegistrySnapshot:
    config_entries: tuple[ConfigEntrySnap, ...] = ()
    devices: tuple[DeviceSnap, ...] = ()
    entities: tuple[EntitySnap, ...] = ()
    states: tuple[StateSnap, ...] = ()
    areas: tuple[AreaSnap, ...] = ()
