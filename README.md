# Pico ADS-B Radar

A live aircraft radar for the **Raspberry Pi Pico 2 W** and the [Waveshare Pico-LCD-1.14](https://www.waveshare.com/wiki/Pico-LCD-1.14) (240×135 LCD with buttons). Written in MicroPython. It pulls ADS-B data over WiFi from free, key-less APIs and shows nearby planes on a radar, a list and a detail screen.

![Pico ADS-B Radar](pictures/image2.jpeg)

## Features

- Radar, list and detail views, with a database info panel on the radar
- Aircraft type, registration, owner and route lookups
- Emergency squawks (7500 / 7600 / 7700) highlighted in red
- Network work runs on a second thread, so the UI never freezes

## Data sources

- Positions: [adsb.fi](https://adsb.fi) open data (personal, non-commercial use)
- Type, owner and route: [adsbdb.com](https://www.adsbdb.com)

## Install

1. Flash MicroPython for the Pico 2 W.
2. Copy `lcd_display.py`, `config.py` and `main.py` to the Pico.
3. Edit `config.py`: set `SSID`, `PASSWORD`, `LAT` and `LON`.
4. Run `main.py`. It also starts automatically on power-up.

## Controls

| Button | Action |
|---|---|
| LEFT / RIGHT | Switch view (Radar, List, Detail) |
| UP / DOWN | Select aircraft |
| MIDDLE | Refresh now |
| A | Cycle radar zoom range |
| B | Radar only: toggle flight data / database info panel |

## License

MIT
