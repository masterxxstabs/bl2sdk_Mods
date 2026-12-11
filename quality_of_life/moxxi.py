"""
Moxxi weapon upgrades.

Walk up to Moxxi with the weapon you want upgraded in your hands and press the upgrade key. She
quotes the price of raising it one level; press the key again within a few seconds to pay. Every
upgrade you buy makes the next one more expensive. That count is stored in the character's own save
file, so each character has their own prices.
"""
import time
from contextlib import suppress
from copy import copy
from typing import Any

from mods_base import ENGINE, SliderOption, get_pc, hook, keybind
from save_options import HiddenSaveOption
from unrealsdk.hooks import Type
from unrealsdk.unreal import BoundFunction, UObject, WeakPointer, WrappedStruct

from .common import (
    BUY_SOUND,
    format_money,
    get_credits,
    is_host,
    play_sound,
    show_message,
    spend_credits,
)

TITLE = "Moxxi's Upgrades"
INTERACT_RANGE = 600.0  # Unreal units, roughly six metres: enough to reach her across the bar.
CONFIRM_SECONDS = 6.0

# ============================================================================================== #
# Options and saved data

base_price_option = SliderOption(
    "Moxxi Base Price",
    value=5000,
    min_value=0,
    max_value=100000,
    step=500,
    description="What Moxxi charges for your first weapon level upgrade.",
)
price_increase_option = SliderOption(
    "Moxxi Price Increase",
    value=2500,
    min_value=0,
    max_value=100000,
    step=500,
    description="How much more each upgrade costs than the previous one. Tracked per character.",
)
options = (base_price_option, price_increase_option)

# Stored in the character save file, not in the mod's settings.
upgrades_bought = HiddenSaveOption("moxxi_upgrades_bought", 0)
save_options = (upgrades_bought,)


def next_price() -> int:
    return int(base_price_option.value + price_increase_option.value * upgrades_bought.value)


# ============================================================================================== #
# Finding Moxxi


def _is_moxxi(pawn: UObject) -> bool:
    """Moxxi's NPC is identified by her AI class, balance definition, or display name."""
    if pawn.Class.Name == "WillowPlayerPawn":
        return False
    names: list[str] = []
    try:
        if (ai_class := pawn.AIClass) is not None:
            names.append(ai_class._path_name())
            names.append(str(ai_class.DefaultDisplayName or ""))
    except AttributeError:
        pass
    try:
        if (balance := pawn.BalanceDefinitionState.BalanceDefinition) is not None:
            names.append(balance._path_name())
    except AttributeError:
        pass
    return any("moxxi" in name.lower() for name in names)


def _distance(a: UObject, b: UObject) -> float:
    la, lb = a.Location, b.Location
    return ((la.X - lb.X) ** 2 + (la.Y - lb.Y) ** 2 + (la.Z - lb.Z) ** 2) ** 0.5


def find_moxxi(pawn: UObject) -> UObject | None:
    """Returns Moxxi if she's within reach of the given player pawn."""
    world = ENGINE.GetCurrentWorldInfo()
    if world is None:
        return None
    other = world.PawnList
    for _ in range(4096):  # the pawn list is a linked list; never loop forever on a bad pointer
        if other is None:
            break
        if other != pawn and _is_moxxi(other) and _distance(other, pawn) <= INTERACT_RANGE:
            return other
        other = other.NextPawn
    return None


# ============================================================================================== #
# Replacing the weapon


def level_cap(pawn: UObject) -> int:
    """The highest level a weapon can go to: your level, plus your unlocked OP levels in BL2."""
    cap = int(pawn.GetExpLevel())
    with suppress(AttributeError):  # TPS/AoDK have no OP levels
        cap += int(pawn.Controller.PlayerReplicationInfo.NumOverpowerLevelsUnlocked)
    return cap


_created_items: list[UObject] = []


# Not in the mod's hook list: only enabled while we rebuild a weapon. Whenever an item moves, the
# game deletes it and builds a fresh copy from its definition data, and setting the copy's mark is
# the last step of that - so this is how we get hold of the copy.
@hook("Engine.WillowInventory:SetMark", Type.POST)
def _capture_created_item(
    obj: UObject,
    _args: WrappedStruct,
    _ret: Any,
    _func: BoundFunction,
) -> None:
    _created_items.append(obj)


def _add_weapon(
    inventory: UObject,
    owner: UObject,
    definition: WrappedStruct,
    mark: Any,
    quick_slot: Any,
) -> UObject | None:
    """Adds a weapon built from the definition and equips it into the quick slot if possible."""
    _created_items.clear()
    _capture_created_item.enable()
    try:
        inventory.ClientAddWeaponToBackpack(
            DefinitionData=definition,
            Mark=mark,
            bReadyAfterAdd=False,
        )
        if not _created_items:
            return None
        if _created_items[-1].CanBeUsedBy(owner):
            # Equipping rebuilds the weapon yet again; the hook catches that copy too.
            inventory.ReadyBackpackInventory(_created_items[-1], quick_slot)
        new_weapon = _created_items[-1]
    finally:
        _capture_created_item.disable()
        _created_items.clear()

    new_weapon.Owner = owner
    return new_weapon


def replace_with_level(weapon: UObject, level: int) -> UObject | None:
    """
    Replaces an equipped weapon with an identical copy at a different level, in the same quick slot.

    Returns the new weapon. If the game doesn't create it, gives the original back and returns None.
    """
    owner = weapon.Owner
    inventory = owner.InvManager

    # Gather everything first: the original is gone as soon as it's removed.
    original = copy(weapon.DefinitionData)
    upgraded = copy(original)
    upgraded.ManufacturerGradeIndex = level
    upgraded.GameStage = level  # what the weapon's stats scale with; keep it in sync
    quick_slot = weapon.QuickSelectSlot
    mark = weapon.Mark

    inventory.RemoveFromInventory(weapon)

    new_weapon = _add_weapon(inventory, owner, upgraded, mark, quick_slot)
    if new_weapon is None:
        _add_weapon(inventory, owner, original, mark, quick_slot)
    return new_weapon


# ============================================================================================== #
# The interaction

# (weapon, level it was quoted at, quoted price, time the quote expires)
_quote: tuple[WeakPointer, int, int, float] | None = None


def _weapon_name(weapon: UObject) -> str:
    try:
        return str(weapon.GetShortHumanReadableName() or "") or "your weapon"
    except AttributeError:
        return "your weapon"


@keybind(
    "Moxxi: Upgrade Held Weapon",
    "U",
    description="Ask Moxxi to upgrade the weapon you're holding.",
)
def upgrade_keybind() -> None:
    """First press quotes a price, a second press within a few seconds buys the upgrade."""
    global _quote

    pc = get_pc()
    pawn = pc.Pawn
    if pawn is None:
        return
    # Inventory and money changes only stick when made by the host.
    if not is_host(pc):
        show_message(pc, TITLE, "Only the host can use Moxxi's upgrades in co-op.")
        return

    weapon = pawn.Weapon
    if weapon is None or weapon.Class.Name != "WillowWeapon":
        show_message(pc, TITLE, "Hold the weapon you want Moxxi to upgrade.")
        return

    if find_moxxi(pawn) is None:
        _quote = None
        show_message(pc, TITLE, "Moxxi needs to be right next to you to upgrade weapons.")
        return

    name = _weapon_name(weapon)
    level = int(weapon.DefinitionData.ManufacturerGradeIndex)
    cap = level_cap(pawn)
    if level >= cap:
        _quote = None
        show_message(
            pc,
            TITLE,
            f"{name} is already level {level}.\nMoxxi can't take it past your own level ({cap}).",
        )
        return

    price = next_price()
    quote = _quote
    if (
        quote is not None
        and quote[0]() == weapon
        and quote[1:3] == (level, price)
        and time.monotonic() <= quote[3]
    ):
        _quote = None
        _buy(pc, weapon, name, level, price)
        return

    wallet = get_credits(pc)
    if wallet < price:
        _quote = None
        show_message(
            pc,
            TITLE,
            f"Upgrading {name} costs {format_money(price)}.\n"
            f"You only have {format_money(wallet)}, sugar.",
        )
        return

    _quote = (WeakPointer(weapon), level, price, time.monotonic() + CONFIRM_SECONDS)
    show_message(
        pc,
        TITLE,
        f"Upgrade {name} from level {level} to {level + 1} for {format_money(price)}?\n"
        f"Press [{upgrade_keybind.key}] again to pay.",
        CONFIRM_SECONDS,
    )


def _buy(pc: UObject, weapon: UObject, name: str, level: int, price: int) -> None:
    if get_credits(pc) < price:
        show_message(pc, TITLE, "You can't afford that anymore, sugar.")
        return

    if replace_with_level(weapon, level + 1) is None:
        show_message(pc, TITLE, f"Moxxi couldn't work on {name}. You haven't been charged.")
        return

    spend_credits(pc, price)
    upgrades_bought.value += 1
    play_sound(pc, BUY_SOUND)
    show_message(
        pc,
        TITLE,
        f"{name} is now level {level + 1}.\nNext upgrade: {format_money(next_price())}.",
    )
    # Writes the save right away, so the money spent, the new weapon and the raised price stick.
    upgrades_bought.save()


def on_disable() -> None:
    global _quote
    _quote = None
    _capture_created_item.disable()
