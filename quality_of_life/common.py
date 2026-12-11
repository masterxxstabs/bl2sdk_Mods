"""Small helpers shared by the features of this mod."""
from typing import TYPE_CHECKING

import unrealsdk
from mods_base import Game, ObjectFlags, get_pc
from ui_utils import show_hud_message
from unrealsdk import logging
from unrealsdk.unreal import UObject

if TYPE_CHECKING:
    from enum import auto

    from unrealsdk.unreal._uenum import UnrealEnum  # pyright: ignore[reportMissingModuleSource]

    class ECurrencyType(UnrealEnum):
        CURRENCY_Credits = auto()

    class ENetRole(UnrealEnum):
        ROLE_None = auto()
        ROLE_SimulatedProxy = auto()
        ROLE_AutonomousProxy = auto()
        ROLE_Authority = auto()

    class ESkillEventType(UnrealEnum):
        SEVT_OnPaidCashForUse = auto()  # TPS only

else:
    ECurrencyType = unrealsdk.find_enum("ECurrencyType")
    ENetRole = unrealsdk.find_enum("ENetRole")
    ESkillEventType = unrealsdk.find_enum("ESkillEventType")

BUY_SOUND = "Ake_UI.UI_Vending.Ak_Play_UI_Vending_Buy"


def is_host(pc: UObject) -> bool:
    """True if this controller's inventory and money are authoritative (offline, or the host)."""
    return pc.Role >= ENetRole.ROLE_Authority


def show_message(pc: UObject, title: str, message: str, duration: float = 4.0) -> None:
    """Shows a HUD message, but only to the local player - a remote co-op player has no HUD here."""
    if pc == get_pc():
        show_hud_message(title, message, duration)


_sound_cache: dict[str, UObject] = {}


def play_sound(actor: UObject, event_path: str) -> None:
    """Plays an AkEvent on an actor. Sound is cosmetic, so this never raises."""
    try:
        event = _sound_cache.get(event_path)
        if event is None:
            event = unrealsdk.find_object("AkEvent", event_path)
            event.ObjectFlags |= ObjectFlags.KEEP_ALIVE
            _sound_cache[event_path] = event
        actor.PlayAkEvent(event)
    except Exception as error:  # noqa: BLE001
        logging.warning(f"[Quality of Life] Could not play {event_path}: {error}")


def format_money(amount: int) -> str:
    return f"${amount:,}"


def get_credits(pc: UObject) -> int:
    return int(pc.PlayerReplicationInfo.GetCurrencyOnHand(ECurrencyType.CURRENCY_Credits))


def spend_credits(pc: UObject, amount: int) -> None:
    """Takes money from a player, and lets the game know cash was spent."""
    if amount <= 0:
        return
    pc.PlayerReplicationInfo.AddCurrencyOnHand(ECurrencyType.CURRENCY_Credits, -amount)

    # In TPS, spending cash is what removes the Doppelganger's "Money is Power" stacks.
    if Game.get_current() is Game.TPS:
        pc.GetSkillManager().NotifySkillEvent(
            ESkillEventType.SEVT_OnPaidCashForUse, pc, pc, None, None,
        )
