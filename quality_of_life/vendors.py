"""
BL3 style alt-use for ammo and health vending machines.

Ammo and health machines get a second prompt next to the normal "Use" one. Pressing the alt-use key
buys a full refill in one go. The price is what buying the individual ammo packs / health vials from
that same machine would cost, multiplied by the "Refill Price" option.
"""
import math
import time
from collections.abc import Iterator
from typing import TYPE_CHECKING, Any

import unrealsdk
from mods_base import BoolOption, ObjectFlags, SliderOption, ValueOption, hook
from unrealsdk import logging
from unrealsdk.hooks import Block
from unrealsdk.unreal import BoundFunction, UObject, WrappedStruct

from .common import BUY_SOUND, get_credits, is_host, play_sound, show_message, spend_credits

if TYPE_CHECKING:
    from enum import auto

    from unrealsdk.unreal._uenum import UnrealEnum  # pyright: ignore[reportMissingModuleSource]

    class EChangeStatus(UnrealEnum):
        CHANGE_Toggle = auto()
        CHANGE_Enable = auto()
        CHANGE_Disable = auto()

    class ECurrencyType(UnrealEnum):
        CURRENCY_Credits = auto()

    class EInteractionIcons(UnrealEnum):
        INTERACTION_ICON_Heal = auto()
        INTERACTION_ICON_Gunner = auto()

    class EShopType(UnrealEnum):
        SType_Weapons = auto()
        SType_Items = auto()
        SType_Health = auto()
        SType_BlackMarket = auto()

    class ETransactionStatus(UnrealEnum):
        TS_TransactionInProgress = auto()
        TS_TransactionComplete = auto()
        TS_TransactionFailed = auto()

    class EUsabilityType(UnrealEnum):
        UT_Primary = auto()
        UT_Secondary = auto()

else:
    EChangeStatus = unrealsdk.find_enum("EChangeStatus")
    ECurrencyType = unrealsdk.find_enum("ECurrencyType")
    EInteractionIcons = unrealsdk.find_enum("EInteractionIcons")
    EShopType = unrealsdk.find_enum("EShopType")
    ETransactionStatus = unrealsdk.find_enum("ETransactionStatus")
    EUsabilityType = unrealsdk.find_enum("EUsabilityType")

AMMO = "ammo"
HEALTH = "health"

# Ammo vendor item definition name -> (resource pool it fills, rounds one purchase gives).
# These are the unmodded game's pack sizes, used to turn the vendor's per-pack price into a
# per-round price.
AMMO_PACKS: dict[str, tuple[str, int]] = {
    "AmmoShop_Assault_Rifle_Bullets": ("Ammo_Combat_Rifle", 54),
    "AmmoShop_Grenade_Protean": ("Ammo_Grenade_Protean", 3),
    "AmmoShop_Laser_Cells": ("Ammo_Combat_Laser", 68),
    "AmmoShop_Patrol_SMG_Clip": ("Ammo_Patrol_SMG", 72),
    "AmmoShop_Repeater_Pistol_Clip": ("Ammo_Repeater_Pistol", 54),
    "AmmoShop_Rocket_Launcher": ("Ammo_Rocket_Launcher", 12),
    "AmmoShop_Shotgun_Shells": ("Ammo_Combat_Shotgun", 24),
    "AmmoShop_Sniper_Rifle_Cartridges": ("Ammo_Sniper_Rifle", 18),
}

# The instant health vial sold by every health vendor heals a quarter of your max health, so a full
# heal is priced as four vials.
HEALTH_VIAL = "BuffDrink_HealingInstant"
HEALTH_VIAL_FRACTION = 0.25

PROMPT_REFRESH_SECONDS = 0.25


# ============================================================================================== #
# Options


def _on_kind_toggled(option: ValueOption[Any], new_value: Any) -> None:
    # Called before the option's value changes, so pass the new value along.
    kind = AMMO if option is ammo_option else HEALTH
    sync_existing_vendors(overrides={kind: bool(new_value)})


ammo_option = BoolOption(
    "Alt-Use Ammo Vendors",
    True,
    description="Ammo vending machines get an alt-use prompt that refills all ammo they sell.",
    on_change_while_enabled=_on_kind_toggled,
)
health_option = BoolOption(
    "Alt-Use Health Vendors",
    True,
    description="Health vending machines get an alt-use prompt that fully heals you.",
    on_change_while_enabled=_on_kind_toggled,
)
refill_price_option = SliderOption(
    "Refill Price (%)",
    value=100,
    min_value=0,
    max_value=300,
    step=5,
    description=(
        "Price of an alt-use refill compared to buying the ammo packs / health vials yourself."
        " 0 makes refills free."
    ),
)
options = (ammo_option, health_option, refill_price_option)


# ============================================================================================== #
# Vendor setup

ICON_INFO: dict[str, tuple[str, str, str]] = {
    # kind: (icon object name, prompt text, EInteractionIcons entry)
    AMMO: ("QoL_Icon_RefillAmmo", "REFILL AMMO", "INTERACTION_ICON_Gunner"),
    HEALTH: ("QoL_Icon_RefillHealth", "REFILL HEALTH", "INTERACTION_ICON_Heal"),
}
icons: dict[str, UObject] = {}


def create_icons() -> None:
    """Creates the alt-use prompt icons, or reuses them if they already exist."""
    if icons:
        return
    base = unrealsdk.find_object(
        "InteractionIconDefinition",
        "GD_InteractionIcons.Default.Icon_DefaultUse",
    )
    for kind, (name, text, icon_enum) in ICON_INFO.items():
        try:
            icon = unrealsdk.find_object(
                "InteractionIconDefinition",
                f"GD_InteractionIcons.Default.{name}",
            )
        except ValueError:
            icon = unrealsdk.construct_object(
                base.Class,
                base.Outer,
                name,
                ObjectFlags.KEEP_ALIVE,
                base,
            )
            icon.Icon = getattr(EInteractionIcons, icon_enum)
            icon.Action = "UseSecondary"
            icon.Text = text
        icons[kind] = icon


def kind_of(vendor: UObject | None, overrides: dict[str, bool] | None = None) -> str | None:
    """Returns AMMO / HEALTH for vending machines we handle (and have enabled), otherwise None."""
    if vendor is None or vendor.Class.Name != "WillowVendingMachine":
        return None
    match vendor.ShopType:
        case EShopType.SType_Items:
            kind, option = AMMO, ammo_option
        case EShopType.SType_Health:
            kind, option = HEALTH, health_option
        case _:
            return None
    enabled = (overrides or {}).get(kind, option.value)
    return kind if enabled else None


def _set_alt_use(vendor: UObject, definition: UObject, kind: str | None) -> None:
    if kind is None or kind not in icons:
        # Vanilla vending machines have no secondary icon, so None restores them.
        definition.HUDIconDefSecondary = None
        vendor.SetUsability(False, EUsabilityType.UT_Secondary)
    else:
        definition.HUDIconDefSecondary = icons[kind]
        vendor.SetUsability(True, EUsabilityType.UT_Secondary)


def sync_existing_vendors(
    *,
    enabled: bool = True,
    overrides: dict[str, bool] | None = None,
) -> None:
    """Adds or removes the alt-use prompt on vending machines already in the map."""
    our_icons = list(icons.values())
    # Several machines share one definition, so decide everything before changing anything.
    changes: list[tuple[UObject, UObject, str | None]] = []
    for vendor in unrealsdk.find_all("WillowVendingMachine"):
        if vendor.Name.startswith("Default__"):
            continue
        definition = vendor.InteractiveObjectDefinition
        if definition is None:
            continue
        kind = kind_of(vendor, overrides) if enabled else None
        if kind is not None or definition.HUDIconDefSecondary in our_icons:
            changes.append((vendor, definition, kind))
    for vendor, definition, kind in changes:
        _set_alt_use(vendor, definition, kind)


# Called whenever an interactive object is created - add the prompt to new vending machines.
@hook("WillowGame.WillowInteractiveObject:InitializeFromDefinition")
def on_interactive_object_init(
    obj: UObject,
    args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> None:
    kind = kind_of(obj)
    if kind is not None and kind in icons:
        args.Definition.HUDIconDefSecondary = icons[kind]
        obj.SetUsability(True, EUsabilityType.UT_Secondary)


# ============================================================================================== #
# Pricing


def _item_definition_name(item: UObject | None) -> str | None:
    if item is None:
        return None
    try:
        definition = item.DefinitionData.ItemDefinition
    except AttributeError:  # weapons have no ItemDefinition
        return None
    return None if definition is None else str(definition.Name)


def _resource_pools(pc: UObject) -> dict[str, UObject]:
    pools: dict[str, UObject] = {}
    manager = pc.ResourcePoolManager
    if manager is None:
        return pools
    for pool in manager.ResourcePools:
        if pool is None or pool.Definition is None or pool.Definition.Resource is None:
            continue
        pools[str(pool.Definition.Resource.Name)] = pool
    return pools


def _ammo_needed(pc: UObject, vendor: UObject) -> Iterator[tuple[UObject, UObject, int, float]]:
    """Yields (vendor item, ammo pool, rounds per pack, rounds missing) for ammo it sells."""
    pools = _resource_pools(pc)
    for item in vendor.ShopInventory:
        pack = AMMO_PACKS.get(_item_definition_name(item) or "")
        if pack is None:
            continue
        pool = pools.get(pack[0])
        if pool is None:
            continue
        # Max can be fractional (e.g. with relics); you can never get the fraction, so ignore it.
        missing = int(pool.GetMaxValue()) - pool.GetCurrentValue()
        if missing > 0:
            yield item, pool, pack[1], missing


def _price_scale() -> float:
    return refill_price_option.value / 100


def _ammo_cost(pc: UObject, vendor: UObject) -> int | None:
    total = 0.0
    anything = False
    for item, _pool, rounds_per_pack, missing in _ammo_needed(pc, vendor):
        anything = True
        pack_price = vendor.GetSellingPriceForInventory(item, pc, 1)
        total += max(1.0, pack_price * missing / rounds_per_pack)
    if not anything:
        return None
    return math.ceil(total * _price_scale())


def _health_cost(pc: UObject, vendor: UObject) -> int | None:
    pawn = pc.Pawn
    if pawn is None:
        return None
    health, max_health = pawn.GetHealth(), pawn.GetMaxHealth()
    if max_health <= 0 or health >= max_health:
        return None
    for item in vendor.ShopInventory:
        if _item_definition_name(item) == HEALTH_VIAL:
            full_heal = vendor.GetSellingPriceForInventory(item, pc, 1) / HEALTH_VIAL_FRACTION
            missing_fraction = 1.0 - health / max_health
            return math.ceil(max(1.0, full_heal * missing_fraction) * _price_scale())
    return None


def refill_cost(pc: UObject, vendor: UObject, kind: str) -> int | None:
    """Price of a full refill, or None if there's nothing to refill."""
    if kind == AMMO:
        return _ammo_cost(pc, vendor)
    return _health_cost(pc, vendor)


# ============================================================================================== #
# Purchasing


def _refill(pc: UObject, vendor: UObject, kind: str) -> None:
    if kind == AMMO:
        for _item, pool, _rounds, _missing in list(_ammo_needed(pc, vendor)):
            pool.SetCurrentValue(pool.GetMaxValue())
    else:
        pawn = pc.Pawn
        pawn.SetHealth(pawn.GetMaxHealth())


# Called when a player presses the alt-use key on something. This runs before the game's own "can
# you afford it" check (which uses the price on the prompt), so we always charge the real price.
@hook("WillowGame.WillowPlayerController:PerformedSecondaryUseAction")
def on_secondary_use(
    obj: UObject,
    _args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> tuple[type[Block], bool] | None:
    # Only the host hands out ammo/health and takes money; clients forward the press to the host.
    if not is_host(obj):
        return None
    vendor = obj.CurrentUsableObject
    kind = kind_of(vendor)
    if kind is None:
        return None

    # Make the game re-evaluate the use prompt right away.
    obj.UsableObjectUpdateTime = 0.0

    cost = refill_cost(obj, vendor, kind)
    if cost is None:
        what = "ammo" if kind == AMMO else "health"
        show_message(obj, "Nothing to refill", f"Your {what} is already full.", 2.0)
        return Block, False

    if get_credits(obj) < cost:
        obj.NotifyUnableToAffordUsableObject(EUsabilityType.UT_Secondary)
        return Block, False

    if cost > 0:
        spend_credits(obj, cost)
        obj.SetPendingTransactionStatus(ETransactionStatus.TS_TransactionComplete)

    _refill(obj, vendor, kind)
    play_sound(vendor, BUY_SOUND)
    update_prompt_costs(obj)
    return Block, True


# ============================================================================================== #
# Keeping the price on the prompt current

# player controller -> refill vendors they're currently standing near
nearby: dict[UObject, set[UObject]] = {}


def update_prompt_costs(pc: UObject) -> None:
    for vendor in nearby.get(pc, ()):
        kind = kind_of(vendor)
        if kind is None:
            continue
        vendor.Behavior_ChangeUsabilityCost(
            EChangeStatus.CHANGE_Enable,
            ECurrencyType.CURRENCY_Credits,
            refill_cost(pc, vendor, kind) or 0,
            EUsabilityType.UT_Secondary,
        )


# Called when something walks into a vending machine's use radius.
@hook("WillowGame.WillowInteractiveObject:Touch")
def on_touch(obj: UObject, args: WrappedStruct, _ret: Any, _func: BoundFunction) -> None:
    if kind_of(obj) is None:
        return
    other = args.Other
    if other is None or other.Class.Name != "WillowPlayerPawn" or other.Controller is None:
        return
    pc = other.Controller
    nearby.setdefault(pc, set()).add(obj)
    update_prompt_costs(pc)
    # Ammo and health change constantly while fighting, so while someone stands near a refill
    # vendor its price is re-checked a few times a second. Otherwise this hook is off.
    refresh_prices_tick.enable()


# Called when something leaves a vending machine's use radius.
@hook("WillowGame.WillowInteractiveObject:UnTouch")
def on_untouch(obj: UObject, args: WrappedStruct, _ret: Any, _func: BoundFunction) -> None:
    if obj.Class.Name != "WillowVendingMachine":
        return
    other = args.Other
    if other is None or other.Class.Name != "WillowPlayerPawn":
        return
    pc = other.Controller
    vendors = nearby.get(pc)
    if vendors is not None:
        vendors.discard(obj)
        if not vendors:
            del nearby[pc]
    if not nearby:
        refresh_prices_tick.disable()


# Called when a loading screen starts - every vendor is about to be destroyed.
@hook("WillowGame.WillowPlayerController:WillowShowLoadingMovie")
def on_loading_screen(*_: Any) -> None:
    stop_refreshing()


_next_refresh: float = 0.0


# Not in the mod's hook list: only enabled while a player is near a refill vendor.
@hook("WillowGame.WillowGameViewportClient:Tick")
def refresh_prices_tick(*_: Any) -> None:
    global _next_refresh
    now = time.monotonic()
    if now < _next_refresh:
        return
    _next_refresh = now + PROMPT_REFRESH_SECONDS
    try:
        for pc in list(nearby):
            update_prompt_costs(pc)
    except Exception as error:  # noqa: BLE001  # never spam an error every frame
        logging.warning(f"[Quality of Life] Stopped updating vendor prices: {error}")
        stop_refreshing()


def stop_refreshing() -> None:
    nearby.clear()
    refresh_prices_tick.disable()


hooks = (on_interactive_object_init, on_secondary_use, on_touch, on_untouch, on_loading_screen)


def on_enable() -> None:
    create_icons()
    sync_existing_vendors()


def on_disable() -> None:
    stop_refreshing()
    sync_existing_vendors(enabled=False)
