from mods_base import build_mod
from save_options import register_save_options

from . import moxxi, vendors

__all__: tuple[str, ...] = ("mod",)


def on_enable() -> None:
    vendors.on_enable()


def on_disable() -> None:
    vendors.on_disable()
    moxxi.on_disable()


# Name, version, author, description and supported games come from pyproject.toml.
mod = build_mod(
    options=(*vendors.options, *moxxi.options),
    keybinds=(moxxi.upgrade_keybind,),
    hooks=vendors.hooks,
    on_enable=on_enable,
    on_disable=on_disable,
)

register_save_options(mod, save_options=moxxi.save_options, mod_identifier="quality_of_life")
