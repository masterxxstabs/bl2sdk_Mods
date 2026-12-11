# Quality of Life

A mod for the current [Borderlands 2/TPS mod manager](https://github.com/bl-sdk/willow2-mod-manager)
(v3.8 or newer, Python 3.14). Works in Borderlands 2, also loads in TPS and AoDK.

## Install
Put `quality_of_life.sdkmod` into your `sdk_mods` folder (next to the game's `Binaries` folder),
then enable **Quality of Life** in the in-game **Mods** menu. It uses `save_options` and `ui_utils`,
both of which ship with the mod manager.

## Features

### Alt-use ammo and health vendors (like BL3)
- Ammo and health vending machines get a second prompt, **REFILL AMMO** / **REFILL HEALTH**, showing
  the price of a full refill.
- Press the alt-use key (the button shown on the prompt) to refill everything in one go.
- The price is what buying the ammo packs / instant-health vials from that same machine would cost.
  Ammo types the machine doesn't sell yet aren't refilled.
- Options: toggle each vendor type, and scale the price with **Refill Price (%)** (0 % = free).

### Moxxi's weapon upgrades
1. Walk up to Moxxi (within roughly six metres), holding the weapon you want upgraded.
2. Press **U** (rebind in the mod's keybinds). Moxxi quotes the price for one level.
3. Press **U** again within six seconds to pay. The weapon is rebuilt one level higher and goes back
   into the same weapon slot, and the game saves.

- Weapons can't go above your own level (plus your unlocked OP levels in BL2).
- Every upgrade costs more than the last: `Base Price + Price Increase × upgrades bought`.
  Both are options (defaults $5,000 and $2,500).
- The number of upgrades bought is stored in each character's own save file, so every character
  has their own prices, and a new character starts at the base price.

## Multiplayer
Host only: only the host needs the mod. In co-op, clients get alt-use vendors through the host.
The Moxxi upgrade only works for the host.

Don't run this together with apple1417's **Alt Use Vendors** - both change the same vendor prompts.

# Changelog

## v2.0
- Ported to the current mod manager (v3.8+, `mods_base`). The old PythonSDK version is no longer
  supported.
- Moxxi's upgrade count is now stored in the character save file instead of a separate json file.
- If the game fails to build the upgraded weapon, you get the original back and aren't charged.

## v1.0
- Initial release for the old PythonSDK.
