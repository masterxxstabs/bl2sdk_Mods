"""
Moxxi weapon upgrades.

Walk up to Moxxi with the weapon you want upgraded in your hands and press the "Moxxi: Upgrade Held
Weapon" key. She quotes the price of raising it by one level; press the key again within a few
seconds to pay. Every upgrade you buy makes the next one more expensive, and that count is saved per
character.
"""
import json
import os
import time
from typing import Dict, Optional, Tuple

import unrealsdk

from . import helpers

TITLE = "Moxxi's Upgrades"
INTERACT_RANGE = 600.0  # Unreal units, roughly six metres; enough to reach her across the bar.
CONFIRM_SECONDS = 6.0
BUY_SOUND = "Ake_UI.UI_Vending.Ak_Play_UI_Vending_Buy"
SAVE_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "moxxi_upgrades.json")


def _is_moxxi(pawn: unrealsdk.UObject) -> bool:
    """Moxxi's NPC is identified by her AI class, balance definition or display name."""
    if pawn.Class.Name == "WillowPlayerPawn":
        return False
    names = []
    try:
        ai_class = pawn.AIClass
        if ai_class is not None:
            names.append(helpers.path_name(ai_class))
            names.append(str(ai_class.DefaultDisplayName or ""))
    except AttributeError:
        pass
    try:
        names.append(helpers.path_name(pawn.BalanceDefinitionState.BalanceDefinition))
    except AttributeError:
        pass
    return any("moxxi" in name.lower() for name in names)


def find_moxxi(pawn: unrealsdk.UObject) -> Optional[unrealsdk.UObject]:
    """Returns Moxxi if she is within reach of the given player pawn."""
    world = unrealsdk.GetEngine().GetCurrentWorldInfo()
    if world is None:
        return None
    other = world.PawnList
    for _ in range(4096):  # the pawn list is a linked list; never loop forever on a bad pointer
        if other is None:
            break
        if other != pawn and _is_moxxi(other) and helpers.distance(other, pawn) <= INTERACT_RANGE:
            return other
        other = other.NextPawn
    return None


def level_cap(pc: unrealsdk.UObject) -> int:
    """The highest level a weapon can be upgraded to: your level, plus unlocked OP levels in BL2."""
    pri = pc.PlayerReplicationInfo
    cap = int(pri.ExpLevel)
    try:
        cap += int(pri.NumOverpowerLevelsUnlocked)
    except AttributeError:  # TPS has no OP levels
        pass
    return cap


def _definition_with_level(data: unrealsdk.FStruct, level: int) -> tuple:
    """Copies a WeaponDefinitionData struct, changing only its level."""
    return (
        data.WeaponTypeDefinition,
        data.BalanceDefinition,
        data.ManufacturerDefinition,
        level,  # ManufacturerGradeIndex: the level shown on the item card
        data.BodyPartDefinition,
        data.GripPartDefinition,
        data.BarrelPartDefinition,
        data.SightPartDefinition,
        data.StockPartDefinition,
        data.ElementalPartDefinition,
        data.Accessory1PartDefinition,
        data.Accessory2PartDefinition,
        data.MaterialPartDefinition,
        data.PrefixPartDefinition,
        data.TitlePartDefinition,
        level,  # GameStage: what the weapon's stats scale with
        data.UniqueId,
    )


def _weapon_name(weapon: unrealsdk.UObject) -> str:
    try:
        name = str(weapon.GetShortHumanReadableName() or "")
    except AttributeError:
        name = ""
    return name or "your weapon"


def replace_with_level(pc: unrealsdk.UObject, weapon: unrealsdk.UObject, level: int) -> Optional[unrealsdk.UObject]:
    """
    Swaps the given equipped weapon for an identical copy at the given level, in the same quick slot.

    Returns None, and changes nothing, if the copy could not be made or the player could not equip it.
    """
    pawn = pc.Pawn
    definition = weapon.DefinitionData
    weapon_type = definition.WeaponTypeDefinition
    if weapon_type is None or weapon_type.InventoryClass is None:
        return None

    # Build the new weapon first, so a failure here never costs the player their old one.
    new_weapon = pc.Spawn(weapon_type.InventoryClass)
    if new_weapon is None:
        return None
    new_weapon.InitializeFromDefinitionData(_definition_with_level(definition, level), pawn, False)
    if not new_weapon.CanBeUsedBy(pawn):
        new_weapon.Destroy()
        return None
    new_weapon.SetMark(weapon.GetMark())

    slot = weapon.QuickSelectSlot
    inventory = pawn.InvManager
    inventory.RemoveFromInventory(weapon, False)
    inventory.PendingQuickSlot = slot
    new_weapon.GiveTo(pawn, True)
    return new_weapon


class MoxxiUpgrades:
    def __init__(self) -> None:
        self.base_price: int = 5000
        self.price_increase: int = 2500

        self._counts: Dict[str, int] = self._load_counts()
        # (weapon, level it was quoted at, quoted price, time the quote expires)
        self._quote: Optional[Tuple[unrealsdk.UObject, int, int, float]] = None

    # ------------------------------------------------------------------------------------------- #
    # Price tracking

    @staticmethod
    def _load_counts() -> Dict[str, int]:
        try:
            with open(SAVE_FILE) as file:
                data = json.load(file)
            return {str(key): int(value) for key, value in data.items()}
        except (OSError, ValueError, AttributeError):
            return {}

    def _save_counts(self) -> None:
        try:
            with open(SAVE_FILE, "w") as file:
                json.dump(self._counts, file, indent=2)
        except OSError as error:
            unrealsdk.Log(f"[Quality of Life] Could not save Moxxi upgrade counts: {error}")

    @staticmethod
    def _character_key(pc: unrealsdk.UObject) -> str:
        """Identifies the loaded character by save file, so each character has its own prices."""
        save_game = pc.GetCachedSaveGame()
        if save_game is not None:
            name = pc.GetSaveGameNameFromid(save_game.SaveGameId)
            if name:
                return str(name)
        return "unknown"

    def upgrades_bought(self, pc: unrealsdk.UObject) -> int:
        return self._counts.get(self._character_key(pc), 0)

    def next_price(self, pc: unrealsdk.UObject) -> int:
        return self.base_price + self.price_increase * self.upgrades_bought(pc)

    # ------------------------------------------------------------------------------------------- #
    # Interaction

    def request_upgrade(self, key_name: str) -> None:
        """Called when the upgrade key is pressed: first press quotes a price, second press buys."""
        pc = helpers.get_pc()
        pawn = pc.Pawn if pc is not None else None
        if pawn is None:
            return
        # Inventory and money changes only stick when made by the host.
        if pc.Role < helpers.enum_value("ENetRole", "ROLE_Authority"):
            helpers.show_message(pc, TITLE, "Only the host can use Moxxi's upgrades in co-op.")
            return

        weapon = pawn.Weapon
        if weapon is None or weapon.Class.Name != "WillowWeapon":
            helpers.show_message(pc, TITLE, "Hold the weapon you want Moxxi to upgrade.")
            return

        if find_moxxi(pawn) is None:
            self._quote = None
            helpers.show_message(pc, TITLE, "Moxxi needs to be right next to you to upgrade weapons.")
            return

        name = _weapon_name(weapon)
        level = int(weapon.DefinitionData.ManufacturerGradeIndex)
        cap = level_cap(pc)
        if level >= cap:
            self._quote = None
            helpers.show_message(
                pc, TITLE,
                f"{name} is already level {level}.\nMoxxi can't take it past your own level ({cap})."
            )
            return

        price = self.next_price(pc)
        wallet = helpers.get_credits(pc)

        quote = self._quote
        if quote is not None and quote[0] == weapon and quote[1] == level and quote[2] == price and time.time() <= quote[3]:
            self._quote = None
            self._buy(pc, weapon, name, level, price)
            return

        if wallet < price:
            self._quote = None
            helpers.show_message(
                pc, TITLE,
                f"Upgrading {name} costs {helpers.format_money(price)}.\n"
                f"You only have {helpers.format_money(wallet)}, sugar."
            )
            return

        self._quote = (weapon, level, price, time.time() + CONFIRM_SECONDS)
        helpers.show_message(
            pc, TITLE,
            f"Upgrade {name} from level {level} to {level + 1} for {helpers.format_money(price)}?\n"
            f"Press [{key_name}] again to pay.",
            CONFIRM_SECONDS,
        )

    def _buy(self, pc: unrealsdk.UObject, weapon: unrealsdk.UObject, name: str, level: int, price: int) -> None:
        if helpers.get_credits(pc) < price:
            helpers.show_message(pc, TITLE, "You can't afford that anymore, sugar.")
            return

        if replace_with_level(pc, weapon, level + 1) is None:
            helpers.show_message(pc, TITLE, f"Moxxi couldn't work on {name}. You haven't been charged.")
            return

        helpers.spend_credits(pc, price)
        key = self._character_key(pc)
        self._counts[key] = self._counts.get(key, 0) + 1
        self._save_counts()
        helpers.play_sound(pc, BUY_SOUND)

        helpers.show_message(
            pc, TITLE,
            f"{name} is now level {level + 1}.\nNext upgrade: {helpers.format_money(self.next_price(pc))}."
        )
