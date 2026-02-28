# HA Battery Monitor - macOS Setup

## Prerequisites

- macOS 10.15 (Catalina) or later
- Stream Deck software 6.4 or later
- Python 3.9+ (check with `python3 --version`)
- Home Assistant with a long-lived access token

## Install Dependencies

```bash
pip3 install websocket-client Pillow
```

Or using the requirements file:

```bash
pip3 install -r /path/to/com.greg.habattery.sdPlugin/code/requirements.txt
```

## Configure

1. Open `code/main.py` and edit the settings near the top:

```python
HA_HOST   = "192.168.1.50"              # Your HA IP or hostname
HA_PORT   = "8123"                      # HA port
HA_TOKEN  = "paste_your_token_here"     # Long-lived access token
HA_ENTITY = "sensor.phone_battery_level" # Battery entity ID
USE_SSL   = False                       # True if you use HTTPS
```

To create a long-lived access token in Home Assistant:
- Go to your HA Profile (click your name in the sidebar)
- Scroll to **Security** > **Long-Lived Access Tokens**
- Click **Create Token**, give it a name, and copy the token

To find your battery entity ID:
- In HA, go to **Developer Tools** > **States**
- Search for "battery"

## Install the Plugin

1. Make the launcher script executable:

```bash
chmod +x code/run.sh
```

2. Copy the entire `com.greg.habattery.sdPlugin` folder to the Stream Deck plugins directory:

```bash
cp -r com.greg.habattery.sdPlugin ~/Library/Application\ Support/com.elgato.StreamDeck/Plugins/
```

3. Restart the Stream Deck application.

4. Add the **Battery Level** button from the **Home Assistant** category to your Stream Deck.
