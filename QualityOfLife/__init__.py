from typing import Any, List

import unrealsdk

from ..ModMenu import (EnabledSaveType, Game, InputEvent, Keybind, ModTypes, Options, RegisterMod,
                       SDKMod)
from .moxxi import MoxxiUpgrades
from .vendors import AMMO, HEALTH, VendorRefills

UPGRADE_KEYBIND = "Moxxi: Upgrade Held Weapon"


class QualityOfLife(SDKMod):
    Name: str = "Quality of Life"
    Author: str = "masterxxstabs"
    Version: str = "1.0"
    Description: str = (
        "Small quality of life additions.\n\n"
        "<b>Alt-use vendors:</b> ammo and health machines get a second prompt that refills all of "
        "your ammo / health in one press, like in BL3.\n\n"
        "<b>Moxxi's upgrades:</b> stand next to Moxxi, hold a weapon and press the upgrade key "
        "(default U). She'll raise it by one level for cash; every upgrade costs more than the last."
    )
    Types: ModTypes = ModTypes.Utility | ModTypes.Gameplay
    SupportedGames: Game = Game.BL2 | Game.TPS | Game.AoDK
    SaveEnabledState: EnabledSaveType = EnabledSaveType.LoadWithSettings

    Keybinds: List[Keybind] = [Keybind(UPGRADE_KEYBIND, Key="U")]

    def __init__(self) -> None:
        self.vendors = VendorRefills()
        self.moxxi = MoxxiUpgrades()

        self.ammo_option = Options.Boolean(
            "Alt-Use Ammo Vendors",
            "Ammo vending machines get an alt-use prompt that refills all ammo they sell.",
            True,
        )
        self.health_option = Options.Boolean(
            "Alt-Use Health Vendors",
            "Health vending machines get an alt-use prompt that fully heals you.",
            True,
        )
        self.refill_price_option = Options.Slider(
            "Refill Price (%)",
            "Price of an alt-use refill compared to buying the ammo packs / health vials yourself. "
            "0 makes refills free.",
            100, 0, 300, 5,
        )
        self.base_price_option = Options.Slider(
            "Moxxi Base Price",
            "What Moxxi charges for your first weapon level upgrade.",
            5000, 0, 100000, 500,
        )
        self.price_increase_option = Options.Slider(
            "Moxxi Price Increase",
            "How much more each upgrade costs than the previous one. Tracked per character.",
            2500, 0, 100000, 500,
        )
        self.Options = [
            self.ammo_option,
            self.health_option,
            self.refill_price_option,
            self.base_price_option,
            self.price_increase_option,
        ]

    def _apply_option(self, option: Options.Base, value: Any) -> None:
        if option is self.ammo_option:
            self.vendors.set_kind_enabled(AMMO, bool(value))
        elif option is self.health_option:
            self.vendors.set_kind_enabled(HEALTH, bool(value))
        elif option is self.refill_price_option:
            self.vendors.price_scale = int(value) / 100
        elif option is self.base_price_option:
            self.moxxi.base_price = int(value)
        elif option is self.price_increase_option:
            self.moxxi.price_increase = int(value)

    def Enable(self) -> None:
        super().Enable()
        for option in self.Options:
            self._apply_option(option, option.CurrentValue)
        self.vendors.enable()

    def Disable(self) -> None:
        self.vendors.disable()
        super().Disable()

    def ModOptionChanged(self, option: Options.Base, new_value: Any) -> None:
        self._apply_option(option, new_value)

    def GameInputPressed(self, bind: Keybind, event: InputEvent) -> None:
        if event != InputEvent.Pressed:
            return
        if bind.Name == UPGRADE_KEYBIND:
            try:
                self.moxxi.request_upgrade(bind.Key)
            except Exception as error:
                unrealsdk.Log(f"[{self.Name}] Moxxi upgrade failed: {error}")


instance = QualityOfLife()
RegisterMod(instance)
