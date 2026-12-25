<!-- ha-marketplace:exclude-start -->
<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="custom_components/arno_fan/brand/dark_logo@2x.png">
    <img alt="" src="custom_components/arno_fan/brand/logo@2x.png" width="320">
  </picture>
</p>
<!-- ha-marketplace:exclude-end -->

# Arno Fan for Home Assistant

The **Arno Fan** integration controls an Arno ceiling fan and its light over radio frequency.
It sends the same signals as the fan's remote through a [radio frequency transmitter](https://www.home-assistant.io/integrations/radio_frequency/) that Home Assistant already has, so it works locally, without a cloud.

You get a fan with six speeds, both directions, and a sleep preset, plus a light and a timer. With a radio frequency receiver, Home Assistant also follows the presses of the physical remote.

> [!NOTE]
> This is a community integration. It's not made or endorsed by Arno, whose name and logo are trademarks of their owner.

## Supported devices

Tested with the **Arno Ultimate VX10** (model code VX501011) only.

Other Arno fans whose remote sets its code with 4 small levers may send the same signals, but none has been tried. The Ultimate VX13, for one, has a remote with a breeze mode and more timer times, which this integration doesn't have. If you try one, [open an issue](https://github.com/felipecrs/ha-arno-fan/issues) with the model and what worked, even if nothing did. To go further, see [Adding a fan](https://github.com/felipecrs/ha-arno-fan/blob/master/CONTRIBUTING.md#adding-a-fan).

## Prerequisites

- A radio frequency transmitter in Home Assistant that sends on 433.92 MHz, such as a [Broadlink RM4 Pro](https://www.home-assistant.io/integrations/broadlink/) or an [ESPHome RF proxy](https://esphome.io/components/radio_frequency/), within range of the fan.
- Optional: a radio frequency receiver, such as [BroadSniff](https://github.com/DAB-LABS/BroadSniff) for an RM4 Pro, to follow the physical remote.
- Optional: a switch that cuts all power to the fan, such as a relay in the wall.

<!-- ha-marketplace:exclude-start -->
## Installation

Install the integration from the Marketplace. Once it's installed, Home Assistant starts the setup.

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=felipecrs&repository=ha-arno-fan&category=integration)
<!-- ha-marketplace:exclude-end -->

## Configuration

1. Go to **Settings** > **Devices & services**.
2. In the bottom right corner, select **Add integration**.
3. From the list, select **Arno Fan**.
4. Enter the following, and select **Submit**.

| Field | Description |
| --- | --- |
| **Radio frequency transmitter** | The transmitter that sends the commands to the fan. |
| **Radio frequency receiver** | Optional. A receiver that hears the fan's remote. |
| **Power switch** | Optional. A switch that cuts all power to the fan. |

5. Set the code of the remote. The fan only obeys the code of its own remote.

| Option | Description |
| --- | --- |
| **Press a button on the remote** | With a receiver. Home Assistant reads the code from the press. |
| **Match the remote's levers** | Check each lever that is up, of the 4 small ones in a box under the remote's battery cover. |
| **Type the code (troubleshooting)** | For a fan that wasn't tested: the first byte the remote sends, in hexadecimal. |

Home Assistant then toggles the fan's light twice, so you can check that the signals reach it. If the power switch is off, it turns it on for this and off again after.
If the light doesn't react, select **Retry** and set the code another way.

Home Assistant can't read the fan, so it starts out taking the light and the fan as off. Turn both off before you add it, or turn the power switch off and on afterwards.

## Supported functionality

### Entities

| Entity | Description |
| --- | --- |
| **Fan** | Turns the fan on and off, with six speeds, forward or reverse, and the **Sleep** preset, a light breeze. |
| **Light** | Turns the fan's light on and off. |
| **Timer** | Turns the fan off after 2, 4, 6, or 8 hours. |
| **Remote** | With a receiver, an event for each press of the physical remote: light, power, speed up, speed down, direction, sleep, and timer. Home Assistant follows the remote through it, so keep it enabled. |

### Behavior

The fan reports nothing back, and apart from the sleep button its remote only toggles things and steps the speed, so Home Assistant keeps the state it expects the fan to be in.

- **Speed**: Home Assistant gets there one press at a time, and the fan keeps it while off.
- **Direction, speed, sleep, and timer while off**: setting one turns the fan on first.
- **Sleep**: a breeze below the first speed. Setting a speed or changing the direction leaves it, and the fan stays in it when you turn it off and on. The fan only sleeps running forward, so choosing **Sleep** in reverse also turns it forward. The `fan.set_preset_mode` action presses the button even when Home Assistant already shows **Sleep**, which brings a fan that is at another speed back in step.
- **Timer**: Home Assistant presses the timer button until the fan is at the time you chose, and takes the fan as off when that time is over.
- **Waits**: presses are sent at least 1 second apart, and 3 seconds after turning the fan on. The light never waits for a fan that is slowing down. After you turn the fan off, it can be turned on again for 8 seconds, then only once 25 seconds have passed. A fan turned on again while it slows down takes about 10 seconds to run, and only the power button is pressed until then. After the direction changes, nothing is sent for 25 seconds. Commands you give meanwhile are sent when the wait ends.
- **Power switch**: turning the switch off resets the fan to off, full speed, and forward, without the sleep mode or a timer. When power comes back, the light is on and the fan is off. Turning the fan on while unpowered turns the switch on and then the light off. Turning the light on while unpowered only turns the switch on. With a receiver, the remote does the same: while the switch is off, its light button turns it on, and its power button turns it on and starts the fan. This works whenever the receiver hears the remote. A switch that was on and stops reporting on or off for more than 3 seconds counts as turned off.
- **Unavailable**: without a power switch, the fan, the light, and the timer are unavailable while the transmitter is. With one, they are unavailable while the switch is, or if the transmitter no longer exists.
- **Without the transmitter**: while it is unavailable, Home Assistant controls the fan through the power switch, the way the manual does for a lost remote. It cuts the power for 3 seconds, then turns it off and on three times for each step, so the light blinks and a change takes up to about 50 seconds. The fan only runs at full speed: choosing another speed, **Sleep**, or a timer shows an error, and any change brings it to full speed and ends the sleep mode and the timer. Changes are made one at a time, so turning the light and the fan off together can start the fan again on the way. The switch has to react quickly. Flipping it yourself stops the change, but stopping the automation that asked for the change doesn't.

> [!IMPORTANT]
> The steps through the power switch and the 3 seconds that start them over were checked on an Ultimate VX10, but with tens of seconds between steps. The 10 seconds Home Assistant leaves between them isn't confirmed. If the fan ends up differently from what Home Assistant shows, turn the power switch off for a few seconds and on again.

## Reconfiguration

To change the transmitter, receiver, power switch, or remote code, or after renaming one of those entities:

1. Go to **Settings** > **Devices & services** and select **Arno Fan**.
2. Select the three dots ⋮ menu next to the entry, and select **Reconfigure**.
3. Make your changes, and select **Submit**.
4. To leave the remote's code as it is, select **Keep the current code**.

## Known limitations

- The fan's manual leaves these points about the sleep mode and the timer open, and they haven't been checked on a fan. Home Assistant assumes that:
  - Each press of the timer button starts the time over, the timer leaves the light as it is, and turning the fan off cancels it.
  - The sleep and timer buttons do nothing while the fan is off.
- Home Assistant can't tell what the fan is really doing. A press that gets lost, or a press on the remote that no receiver hears, leaves Home Assistant out of step. Turning the power switch off and on brings them back in step.
- Home Assistant only knows that the fan lost power when the power switch turns off or becomes unavailable.
- A receiver only hears the remote while it listens. BroadSniff listens during a capture window, which closes after at most 60 seconds without a press. To follow the remote all the time, use a receiver that always listens, such as an ESPHome board with [IR/RF Proxy](https://esphome.io/components/ir_rf_proxy/).
- For a second after the power comes on, the fan counts as still starting. A press on the remote then can turn the light or the fan on, and does nothing else.
- Signals that arrive right after Home Assistant sends the same button are taken as its own echo.
- Presses on the remote while the fan is off don't change the speed or direction.
- Presses of the same button on the remote less than a second apart count as one, so that a held button counts once.

## Troubleshooting

When you [report an issue](https://github.com/felipecrs/ha-arno-fan/issues), attach the diagnostics of the integration.
To download them, go to **Settings** > **Devices & services** and select **Arno Fan**. Then, select the three dots ⋮ menu next to the entry, and select **Download diagnostics**.

<details>
<summary>The fan or the light doesn't react</summary>

#### Description

The signal doesn't reach the fan, or the code isn't the one of its remote.

#### Resolution

1. Move the transmitter closer to the fan.
2. Check that the fan has power.
3. Check that the remote itself still works. If it doesn't, pair the fan with it again, as the fan's manual describes.
4. Reconfigure the integration. If you have a receiver, select **Press a button on the remote**. Without one, select **Match the remote's levers**.

</details>

<details>
<summary>Home Assistant shows the wrong state</summary>

#### Description

A press was lost, or someone used the remote while nothing listened to it.

#### Resolution

1. Turn the power switch off, wait a few seconds, and turn it on. The fan starts again with its light on and its motor off, and Home Assistant shows the same.
2. Without a power switch, or to keep the fan running, use the remote where the receiver doesn't hear it until the fan matches what Home Assistant shows.

</details>

## Removing the integration

This integration follows standard integration removal. No extra steps are required.

1. Go to **Settings** > **Devices & services** and select **Arno Fan**.
2. Select the three dots ⋮ menu next to the entry, and select **Delete**.

To also remove the files of the integration, uninstall it in the Marketplace.
