"""Small wrappers around unrealsdk calls that the features of this mod share."""
from typing import Dict, Optional, Tuple

import unrealsdk

from ..ModMenu import Game


def get_pc() -> unrealsdk.UObject:
    """Returns the local player's controller."""
    return unrealsdk.GetEngine().GamePlayers[0].Actor


_enum_cache: Dict[Tuple[str, str], int] = {}


def enum_value(enum_name: str, value_name: str) -> int:
    """
    Looks up the integer value of an UnrealScript enum entry, e.g. ("EShopType", "SType_Health").

    The legacy SDK hands enums to Python as plain ints, so instead of hard coding numbers (which can
    differ between BL2 and TPS) we read them from the game once and cache them.
    """
    key = (enum_name, value_name)
    if key in _enum_cache:
        return _enum_cache[key]

    for enum in unrealsdk.FindAll("Enum"):
        if enum.Name != enum_name:
            continue
        for index in range(256):
            name = str(enum.GetEnum(enum, index))
            if name == "None":
                break
            if name == value_name:
                _enum_cache[key] = index
                return index

    raise ValueError(f"[Quality of Life] Could not find enum value {enum_name}.{value_name}")


def show_message(pc: unrealsdk.UObject, title: str, message: str, duration: float = 4.0) -> None:
    """Shows a training-text style popup. Silently does nothing for controllers without a HUD."""
    if pc is None:
        return
    hud = pc.GetHUDMovie()
    if hud is None:
        return
    hud.ClearTrainingText()
    hud.AddTrainingText(message, title, duration, (), "", False, 0, pc.PlayerReplicationInfo, True)


_sound_cache: Dict[str, unrealsdk.UObject] = {}


def play_sound(actor: unrealsdk.UObject, event_path: str) -> None:
    """Plays an AkEvent on an actor, if the event can be found. Sound is cosmetic, so never raises."""
    try:
        event: Optional[unrealsdk.UObject] = _sound_cache.get(event_path)
        if event is None:
            event = unrealsdk.FindObject("AkEvent", event_path)
            if event is None:
                return
            unrealsdk.KeepAlive(event)
            _sound_cache[event_path] = event
        actor.PlayAkEvent(event)
    except Exception as error:
        unrealsdk.Log(f"[Quality of Life] Could not play {event_path}: {error}")


def format_money(amount: int) -> str:
    return f"${amount:,}"


def get_credits(pc: unrealsdk.UObject) -> int:
    credits = enum_value("ECurrencyType", "CURRENCY_Credits")
    return int(pc.PlayerReplicationInfo.GetCurrencyOnHand(credits))


def spend_credits(pc: unrealsdk.UObject, amount: int) -> None:
    """Removes money from a player and lets the game know cash was spent."""
    if amount <= 0:
        return
    credits = enum_value("ECurrencyType", "CURRENCY_Credits")
    pc.PlayerReplicationInfo.AddCurrencyOnHand(credits, -amount)

    # In TPS, spending cash is what consumes the Doppelganger's "Money is Power" stacks.
    if Game.GetCurrent() == Game.TPS:
        try:
            event = enum_value("ESkillEventType", "SEVT_OnPaidCashForUse")
        except ValueError:
            return
        pc.GetSkillManager().NotifySkillEvent(event, pc, pc, None, None)


def path_name(obj: Optional[unrealsdk.UObject]) -> str:
    if obj is None:
        return ""
    return str(get_pc().PathName(obj))


def distance(a: unrealsdk.UObject, b: unrealsdk.UObject) -> float:
    la, lb = a.Location, b.Location
    return ((la.X - lb.X) ** 2 + (la.Y - lb.Y) ** 2 + (la.Z - lb.Z) ** 2) ** 0.5
