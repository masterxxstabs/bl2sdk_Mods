# Quality of Life

A [PythonSDK](https://github.com/bl-sdk/PythonSDK) mod for Borderlands 2 (also loads in TPS and AoDK).

## Install
Extract `QualityOfLife.zip` into your `Win32/Mods` folder, so that you end up with
`Win32/Mods/QualityOfLife/__init__.py`. Enable it in the in-game **Mods** menu.

## Features

### Alt-use ammo and health vendors (like BL3)
- Ammo and health vending machines get a second interaction prompt, **REFILL AMMO** / **REFILL HEALTH**,
  showing the price of a full refill.
- Press the alt-use key (the button shown on the prompt) to refill everything in one go.
- The price is what buying the ammo packs / instant-health vials from that same machine would cost.
  Ammo types the machine doesn't sell yet aren't refilled.
- Options: toggle each vendor type, and scale the price with **Refill Price (%)** (0 % = free).

### Moxxi's weapon upgrades
1. Walk up to Moxxi (within roughly six metres), holding the weapon you want upgraded.
2. Press **U** (rebind under *Keybinds → Modded Keybinds*). Moxxi quotes the price for one level.
3. Press **U** again within six seconds to pay. The weapon is rebuilt one level higher and goes back
   into the same weapon slot (the game may switch you to another gun while it does).

- Weapons can't go above your own level (plus your unlocked OP levels in BL2).
- Every upgrade costs more than the last: `Base Price + Price Increase × upgrades bought`.
  Both are options (defaults $5,000 and $2,500).
- The number of upgrades bought is tracked per character in `moxxi_upgrades.json` in the mod folder.
  Delete that file to reset prices.

## Multiplayer
Both features run on the host. In co-op, clients only get alt-use vendors if the host has the mod
enabled. The Moxxi upgrade only works for the host.
