"""
BL3 style alt-use for ammo and health vending machines.

Ammo and health machines get a second prompt next to the normal "Use" one. Pressing the alt-use key
buys a full refill in one go. The price is what buying the individual ammo packs / health vials from
that same machine would cost, multiplied by the "Refill Price" option.
"""
import math
import time
from typing import Dict, Iterator, List, Optional, Set, Tuple

import unrealsdk

from ..ModMenu import Hook, RegisterHooks, RemoveHooks
from . import helpers

AMMO = "ammo"
HEALTH = "health"

# Ammo vendor item definition name -> (resource pool it fills, rounds one purchase gives).
# These are the unmodded game's pack sizes, used to turn the vendor's per-pack price into a
# per-round price.
AMMO_PACKS: Dict[str, Tuple[str, int]] = {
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

BUY_SOUND = "Ake_UI.UI_Vending.Ak_Play_UI_Vending_Buy"

# kind -> (icon object name, prompt text, EInteractionIcons entry)
ICON_INFO: Dict[str, Tuple[str, str, str]] = {
    AMMO: ("QoL_Icon_RefillAmmo", "REFILL AMMO", "INTERACTION_ICON_Gunner"),
    HEALTH: ("QoL_Icon_RefillHealth", "REFILL HEALTH", "INTERACTION_ICON_Heal"),
}

TICK_FUNCTION = "WillowGame.WillowGameViewportClient.Tick"
PROMPT_REFRESH_SECONDS = 0.25


def _item_definition_name(item: Optional[unrealsdk.UObject]) -> Optional[str]:
    if item is None:
        return None
    try:
        definition = item.DefinitionData.ItemDefinition
    except AttributeError:  # weapons have no ItemDefinition
        return None
    return None if definition is None else str(definition.Name)


def _resource_pools(pc: unrealsdk.UObject) -> Dict[str, unrealsdk.UObject]:
    pools: Dict[str, unrealsdk.UObject] = {}
    manager = pc.ResourcePoolManager
    if manager is None:
        return pools
    for pool in manager.ResourcePools:
        if pool is None or pool.Definition is None or pool.Definition.Resource is None:
            continue
        pools[str(pool.Definition.Resource.Name)] = pool
    return pools


class VendorRefills:
    def __init__(self) -> None:
        self.enabled_kinds: Set[str] = {AMMO, HEALTH}
        self.price_scale: float = 1.0

        self._active = False
        self._icons: Dict[str, unrealsdk.UObject] = {}
        # player controller -> refill vendors they are currently standing near
        self._nearby: Dict[unrealsdk.UObject, Set[unrealsdk.UObject]] = {}
        self._tick_name = f"QualityOfLife.VendorRefills.{id(self)}"
        self._ticking = False
        self._next_refresh = 0.0

    # ------------------------------------------------------------------------------------------- #
    # Lifecycle

    def enable(self) -> None:
        self._active = True
        self._create_icons()
        RegisterHooks(self)
        self.sync_existing_vendors()

    def disable(self) -> None:
        self._active = False
        RemoveHooks(self)
        self._stop_ticking()
        self._nearby.clear()
        self.sync_existing_vendors()

    def set_kind_enabled(self, kind: str, enabled: bool) -> None:
        if enabled:
            self.enabled_kinds.add(kind)
        else:
            self.enabled_kinds.discard(kind)
        if self._active:
            self.sync_existing_vendors()

    # ------------------------------------------------------------------------------------------- #
    # Vendor setup

    def _create_icons(self) -> None:
        if self._icons:
            return
        pc = helpers.get_pc()
        base = unrealsdk.FindObject(
            "InteractionIconDefinition", "GD_InteractionIcons.Default.Icon_DefaultUse"
        )
        if base is None:
            unrealsdk.Log("[Quality of Life] Could not find the default use icon.")
            return

        for kind, (name, text, icon_enum) in ICON_INFO.items():
            icon = unrealsdk.FindObject("InteractionIconDefinition", f"GD_InteractionIcons.Default.{name}")
            if icon is None:
                icon = unrealsdk.ConstructObject(Class=base.Class, Outer=base.Outer, Name=name, Template=base)
                unrealsdk.KeepAlive(icon)
                icon.Icon = helpers.enum_value("EInteractionIcons", icon_enum)
                # Writing the string/name fields of a constructed object directly can crash the game
                # when it exits; the console "set" command is the safe way to do it.
                icon_path = pc.PathName(icon)
                pc.ServerRCon(f"set {icon_path} Action UseSecondary")
                pc.ServerRCon(f"set {icon_path} Text {text}")
            self._icons[kind] = icon

    def _kind_of(self, vendor: Optional[unrealsdk.UObject]) -> Optional[str]:
        """Returns AMMO / HEALTH for vending machines we handle, otherwise None."""
        if vendor is None or vendor.Class is None or vendor.Class.Name != "WillowVendingMachine":
            return None
        shop_type = vendor.ShopType
        if shop_type == helpers.enum_value("EShopType", "SType_Items"):
            kind = AMMO
        elif shop_type == helpers.enum_value("EShopType", "SType_Health"):
            kind = HEALTH
        else:
            return None
        return kind if kind in self.enabled_kinds else None

    def _set_alt_use(self, vendor: unrealsdk.UObject, definition: unrealsdk.UObject, kind: Optional[str]) -> None:
        secondary = helpers.enum_value("EUsabilityType", "UT_Secondary")
        if kind is None or kind not in self._icons:
            # Vanilla vending machines have no secondary icon, so None restores them.
            definition.HUDIconDefSecondary = None
            vendor.SetUsability(False, secondary)
        else:
            definition.HUDIconDefSecondary = self._icons[kind]
            vendor.SetUsability(True, secondary)

    def sync_existing_vendors(self) -> None:
        """Adds or removes the alt-use prompt on vending machines that already exist in the map."""
        our_icons = list(self._icons.values())
        # Several machines share one definition, so decide everything before changing anything.
        changes: List[Tuple[unrealsdk.UObject, unrealsdk.UObject, Optional[str]]] = []
        for vendor in unrealsdk.FindAll("WillowVendingMachine"):
            if str(vendor.Name).startswith("Default__"):
                continue
            definition = vendor.InteractiveObjectDefinition
            if definition is None:
                continue
            kind = self._kind_of(vendor) if self._active else None
            if kind is not None or definition.HUDIconDefSecondary in our_icons:
                changes.append((vendor, definition, kind))
        for vendor, definition, kind in changes:
            self._set_alt_use(vendor, definition, kind)

    # ------------------------------------------------------------------------------------------- #
    # Pricing

    def _ammo_needed(self, pc: unrealsdk.UObject, vendor: unrealsdk.UObject) -> Iterator[Tuple[unrealsdk.UObject, unrealsdk.UObject, int, float]]:
        """Yields (vendor item, ammo pool, rounds per pack, rounds missing) for ammo this vendor sells."""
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

    def _ammo_cost(self, pc: unrealsdk.UObject, vendor: unrealsdk.UObject) -> Optional[int]:
        total = 0.0
        anything = False
        for item, _pool, rounds_per_pack, missing in self._ammo_needed(pc, vendor):
            anything = True
            pack_price = vendor.GetSellingPriceForInventory(item, pc, 1)
            total += max(1.0, pack_price * missing / rounds_per_pack)
        if not anything:
            return None
        return int(math.ceil(total * self.price_scale))

    def _health_cost(self, pc: unrealsdk.UObject, vendor: unrealsdk.UObject) -> Optional[int]:
        pawn = pc.Pawn
        if pawn is None:
            return None
        health, max_health = pawn.GetHealth(), pawn.GetMaxHealth()
        if max_health <= 0 or health >= max_health:
            return None
        for item in vendor.ShopInventory:
            if _item_definition_name(item) == HEALTH_VIAL:
                full_heal_price = vendor.GetSellingPriceForInventory(item, pc, 1) / HEALTH_VIAL_FRACTION
                missing_fraction = 1.0 - health / max_health
                return int(math.ceil(max(1.0, full_heal_price * missing_fraction) * self.price_scale))
        return None

    def refill_cost(self, pc: unrealsdk.UObject, vendor: unrealsdk.UObject, kind: str) -> Optional[int]:
        """Price of a full refill, or None if there is nothing to refill."""
        if kind == AMMO:
            return self._ammo_cost(pc, vendor)
        return self._health_cost(pc, vendor)

    def _update_prompt_costs(self, pc: unrealsdk.UObject) -> None:
        change_enable = helpers.enum_value("EChangeStatus", "CHANGE_Enable")
        credits = helpers.enum_value("ECurrencyType", "CURRENCY_Credits")
        secondary = helpers.enum_value("EUsabilityType", "UT_Secondary")
        for vendor in self._nearby.get(pc, ()):
            kind = self._kind_of(vendor)
            if kind is None:
                continue
            cost = self.refill_cost(pc, vendor, kind) or 0
            vendor.Behavior_ChangeUsabilityCost(change_enable, credits, cost, secondary)

    # ------------------------------------------------------------------------------------------- #
    # Purchasing

    def _refill(self, pc: unrealsdk.UObject, vendor: unrealsdk.UObject, kind: str) -> None:
        if kind == AMMO:
            for _item, pool, _rounds, _missing in list(self._ammo_needed(pc, vendor)):
                pool.SetCurrentValue(pool.GetMaxValue())
        else:
            pawn = pc.Pawn
            pawn.SetHealth(pawn.GetMaxHealth())

    @Hook("WillowGame.WillowPlayerController.PerformedSecondaryUseAction")
    def _on_secondary_use(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        # Only the host may hand out ammo/health and take money; clients forward to the host.
        if caller.Role < helpers.enum_value("ENetRole", "ROLE_Authority"):
            return True
        if caller.CurrentUsableObject is None:
            return True
        vendor = caller.CurrentUsableObject.ObjectPointer
        kind = self._kind_of(vendor)
        if kind is None:
            return True

        # Make the game re-evaluate the use prompt right away.
        caller.UsableObjectUpdateTime = 0.0

        # This hook runs before the game's own "can you afford it" check, which uses the displayed
        # price; we work out the real price here, so a stale prompt never blocks a purchase.
        cost = self.refill_cost(caller, vendor, kind)
        if cost is None:
            what = "ammo" if kind == AMMO else "health"
            helpers.show_message(caller, "Nothing to refill", f"Your {what} is already full.", 2.0)
            return False

        if helpers.get_credits(caller) < cost:
            caller.NotifyUnableToAffordUsableObject(helpers.enum_value("EUsabilityType", "UT_Secondary"))
            return False

        if cost > 0:
            helpers.spend_credits(caller, cost)
            caller.SetPendingTransactionStatus(helpers.enum_value("ETransactionStatus", "TS_TransactionComplete"))

        self._refill(caller, vendor, kind)
        helpers.play_sound(vendor, BUY_SOUND)
        self._update_prompt_costs(caller)
        return False

    # ------------------------------------------------------------------------------------------- #
    # Keeping the price on the prompt current

    @Hook("WillowGame.WillowInteractiveObject.InitializeFromDefinition")
    def _on_interactive_object_init(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        kind = self._kind_of(caller)
        if kind is not None and kind in self._icons:
            params.Definition.HUDIconDefSecondary = self._icons[kind]
            caller.SetUsability(True, helpers.enum_value("EUsabilityType", "UT_Secondary"))
        return True

    @Hook("WillowGame.WillowInteractiveObject.Touch")
    def _on_touch(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        if self._kind_of(caller) is None:
            return True
        other = params.Other
        if other is None or other.Class.Name != "WillowPlayerPawn" or other.Controller is None:
            return True

        pc = other.Controller
        self._nearby.setdefault(pc, set()).add(caller)
        self._update_prompt_costs(pc)
        self._start_ticking()
        return True

    @Hook("WillowGame.WillowInteractiveObject.UnTouch")
    def _on_untouch(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        if caller.Class.Name != "WillowVendingMachine":
            return True
        other = params.Other
        if other is None or other.Class.Name != "WillowPlayerPawn":
            return True

        pc = other.Controller
        vendors = self._nearby.get(pc)
        if vendors is not None:
            vendors.discard(caller)
            if not vendors:
                del self._nearby[pc]
        if not self._nearby:
            self._stop_ticking()
        return True

    @Hook("WillowGame.WillowPlayerController.WillowShowLoadingMovie")
    def _on_loading_screen(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        # Every vendor is about to be destroyed; don't hold on to them.
        self._nearby.clear()
        self._stop_ticking()
        return True

    def _start_ticking(self) -> None:
        # Ammo and health change constantly while you fight, so while you stand near a refill
        # vendor, the prompt's price is re-checked a few times a second. Away from vendors, this
        # hook is not registered at all.
        if self._ticking:
            return
        self._ticking = True
        self._next_refresh = 0.0
        unrealsdk.RegisterHook(TICK_FUNCTION, self._tick_name, self._on_tick)

    def _stop_ticking(self) -> None:
        if not self._ticking:
            return
        self._ticking = False
        unrealsdk.RemoveHook(TICK_FUNCTION, self._tick_name)

    def _on_tick(self, caller: unrealsdk.UObject, function: unrealsdk.UFunction, params: unrealsdk.FStruct) -> bool:
        now = time.time()
        if now < self._next_refresh:
            return True
        self._next_refresh = now + PROMPT_REFRESH_SECONDS
        try:
            for pc in list(self._nearby):
                self._update_prompt_costs(pc)
        except Exception as error:  # never spam an error every frame
            unrealsdk.Log(f"[Quality of Life] Stopped updating vendor prices: {error}")
            self._nearby.clear()
            self._stop_ticking()
        return True
