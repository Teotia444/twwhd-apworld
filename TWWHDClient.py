import asyncio
import copy
import os

import sys
from typing import TYPE_CHECKING, Any, Optional

import Utils
from CommonClient import ClientCommandProcessor, CommonContext, get_base_parser, gui_enabled, logger, server_loop
from .Version import VERSION, VERSION_HASH, VERSION_NAME

from .Locations import ISLAND_NAME_TO_SALVAGE_BIT, LOCATION_TABLE, TWWHDLocation
from .randomizers.Charts import ISLAND_NUMBER_TO_NAME

if TYPE_CHECKING:
    import kvui

CONNECTION_REFUSED_GAME_STATUS = (
    "Cemu failed to connect. Please load a randomized ROM for The Wind Waker HD. Trying again in 5 seconds..."
)
CONNECTION_REFUSED_SAVE_STATUS = (
    "Cemu failed to connect. Please load into the save file. Trying again in 5 seconds..."
)
CONNECTION_LOST_STATUS = (
    "Cemu connection was lost. Please restart your emulator and make sure The Wind Waker HD is running."
)
CONNECTION_CONNECTED_STATUS = "Cemu connected successfully."
CONNECTION_INITIAL_STATUS = "Cemu connection has not been initiated."

# Data storage key
AP_VISITED_STAGE_NAMES_KEY_FORMAT = "twwhd_visited_stages_%i"

TEXT_HINT_LOCATIONS = {
    "beedle_shop": ["Great Sea - Beedle Shop 20 Rupee Item"],
    "rock_spire_shop": [
        "Rock Spire Isle - Beedle 500 Rupee Item",
        "Rock Spire Isle - Beedle 950 Rupee Item",
        "Rock Spire Isle - Beedle 900 Rupee Item",
    ],
    "auction_house": [
        "Windfall Island - Auction 5 Rupee",
        "Windfall Island - Auction 40 Rupee",
        "Windfall Island - Auction 60 Rupee",
        "Windfall Island - Auction 80 Rupee",
        "Windfall Island - Auction 100 Rupee",
    ],
    "auction_40": ["Windfall Island - Auction 40 Rupee"],
    "auction_5": ["Windfall Island - Auction 5 Rupee"],
    "auction_60": ["Windfall Island - Auction 60 Rupee"],
    "auction_80": ["Windfall Island - Auction 80 Rupee"],
    "auction_100": ["Windfall Island - Auction 100 Rupee"],
    "savage_labyrinth": [
        "Outset Island - Savage Labyrinth Floor 30",
        "Outset Island - Savage Labyrinth Floor 50",
    ],
    "big_octo_fairy": ["Two Eye Reef - Big Octo Great Fairy"],
}

TEXT_ID_HINT_GROUPS = {
    0x0324: "auction_house",  # 00804: Auction flyer
    0x0345: "savage_labyrinth",  # 00837: Savage Labyrinth sign
    0x0F3D: "beedle_shop",  # 03901: Standard Beedle shop opening
    0x0CFD: "rock_spire_shop",  # 03325: Beedle's Rock Spire letter
    0x2F46: "rock_spire_shop",  # 12102: Rock Spire Beedle shop opening
    0x2F47: "rock_spire_shop",  # 12103: Rock Spire Beedle initial text
    0x2F4A: "rock_spire_shop",  # 12106: Rock Spire Beedle 500 Rupee item
    0x2F4B: "rock_spire_shop",  # 12107: Rock Spire Beedle 900 Rupee item
    0x2F4C: "rock_spire_shop",  # 12108: Rock Spire Beedle 950 Rupee item
    0x2EEF: "big_octo_fairy",  # 12015: Big Octo Great Fairy initial dialogue
    0x32D3: "big_octo_fairy",  # 13011: Big Octo Great Fairy repeat dialogue
    0x32D4: "big_octo_fairy",  # 13012: Also observed during Fisherman dialogue
}

def get_log_path() -> str:
    log_file_path = ''
    if sys.platform == 'win32':
        log_file_path = os.getenv('APPDATA') + "\\Cemu\\log.txt"
    elif sys.platform == 'linux':
        non_flat_log_file_path = os.path.expanduser('~') + "/.local/share/Cemu/log.txt"
        flatpak_log_file_path = os.path.expanduser('~') + "/.var/app/info.cemu.Cemu/data/Cemu/log.txt"
        if (os.path.isfile(non_flat_log_file_path) and os.path.isfile(flatpak_log_file_path)):
            t1 = os.path.getmtime(non_flat_log_file_path)
            t2 = os.path.getmtime(flatpak_log_file_path)
            if t1 > t2:
                log_file_path = non_flat_log_file_path
            else:
                log_file_path = flatpak_log_file_path
        elif os.path.isfile(non_flat_log_file_path):
            log_file_path = non_flat_log_file_path
        else:
            log_file_path = flatpak_log_file_path
    return log_file_path


class TWWHDCommandProcessor(ClientCommandProcessor):
    """
    Command Processor for The Wind Waker HD client commands.

    This class handles commands specific to The Wind Waker HD.
    """

    def __init__(self, ctx: CommonContext):
        """
        Initialize the command processor with the provided context.

        :param ctx: Context for the client.
        """
        super().__init__(ctx)

    async def _cmd_cemu(self) -> None:
        """
        Connects the client to Cemu.
        Display the current Cemu emulator connection status if the client is already connected.
        """
        if isinstance(self.ctx, TWWHDContext) and self.ctx.server and self.ctx.sync_task is None:
            log_file_path = get_log_path()
            if os.path.isfile(log_file_path):
                with open(log_file_path) as f:
                    curr_line = f.readline()
                    while("Init Wii U memory space" not in curr_line):
                        curr_line = f.readline()
                        assert curr_line != "", "Reached EOF in the cemu log file. This most likely means either your Cemu installation is incorrect, or you've not launched the game yet."
                    base_addr = "0x" + curr_line.split("0x")[1].split(")")[0]
                    self.ctx.CEMU_BASE_ADDR = int(base_addr, base=16)

            else:
                logger.info('WARNING: could not automatically fetch the base address for Cemu! Make sure you\'re on the latest Cemu version and that there\'s no log.txt file next to Cemu\'s executable!')
                logger.info('Enter base address:')
                base_addr = await self.ctx.console_input()
                self.ctx.CEMU_BASE_ADDR = int(base_addr, base=16)

            from .helpers.Cemu import cemu_sync_task
            if not self.ctx.sync_task:
                self.ctx.exit_event.clear()
                self.ctx.sync_task = asyncio.create_task(cemu_sync_task(self.ctx), name="CemuSync")

        elif isinstance(self.ctx, TWWHDContext) and not self.ctx.server:
            logger.info(f"Connect to the AP room before connecting to Cemu!")

        elif isinstance(self.ctx, TWWHDContext):
            logger.info(f"Cemu Status: {self.ctx.status}")
        
    async def _cmd_wiiu(self, ip_addr: str) -> None:
        """
        Connects the client to the Wii U.
        Display the current Wii U connection status if the client is already connected.
        """
        logger.info("Attempting connection with the Wii U")
        if isinstance(self.ctx, TWWHDContext) and self.ctx.server and self.ctx.sync_task is None:
            from .helpers.WiiU import wiiu_sync_task, setup_wiiu_mem
            if setup_wiiu_mem(self.ctx, ip_addr) != 0:
                logger.info("Could not connect to the Wii U!")
                return
            if not self.ctx.sync_task:
                self.ctx.exit_event.clear()
                self.ctx.sync_task = asyncio.create_task(wiiu_sync_task(self.ctx), name="WiiUSync")
            logger.info('Wii U is connected!')

        elif isinstance(self.ctx, TWWHDContext) and not self.ctx.server:
            logger.info(f"Connect to the AP room before connecting to the Wii U!")

        elif isinstance(self.ctx, TWWHDContext):
            logger.info(f"Wii U Status: {self.ctx.status}")

class TWWHDContext(CommonContext):
    """
    The context for The Wind Waker HD client.

    This class manages all interactions with the Cemu emulator and the Archipelago server for The Wind Waker HD.
    """

    command_processor = TWWHDCommandProcessor
    game: str = "The Wind Waker HD"
    items_handling: int = 0b111
    

    def __init__(self, server_address: Optional[str], password: Optional[str]) -> None:
        """
        Initialize the TWWHD context.

        :param server_address: Address of the Archipelago server.
        :param password: Password for server authentication.
        """
        super().__init__(server_address, password)
        self.sync_task: Optional[asyncio.Task[None]] = None
        self.status: str = CONNECTION_INITIAL_STATUS
        self.awaiting_rom: bool = False
        self.has_send_death: bool = False
        self.give_death_func: Optional[function] = None
        self.forward_message_func: Optional[function] = None

        # Bitfields used for checking locations.
        self.charts_bitfield: int
        self.chests_bitfields: dict[int, int]
        self.switches_bitfields: dict[int, int]
        self.pickups_bitfields: dict[int, int]
        self.curr_stage_chests_bitfield: int
        self.curr_stage_switches_bitfield: int
        self.curr_stage_pickups_bitfield: int

        # Keep track of when the player received their first progressive magic meter.
        self.received_magic_idx: int = -1

        # A dictionary that maps salvage locations to their sunken treasure bit.
        self.salvage_locations_map: dict[str, int] = {}

        # Name of the current stage as read from the game's memory. Sent to trackers whenever its value changes to
        # facilitate automatically switching to the map of the current stage.
        self.current_stage_name: str = ""

        # Set of visited stages. A dictionary (used as a set) of all visited stages is set in the server's data storage
        # and updated when the player visits a new stage for the first time. To track which stages are new and need to
        # cause the server's data storage to update, the TWW AP Client keeps track of the visited stages in a set.
        # Trackers can request the dictionary from data storage to see which stages the player has visited.
        # It starts as `None` until it has been read from the server.
        self.visited_stage_names: Optional[set[str]] = None

        self.CEMU_BASE_ADDR: int = 0x0
        self.text_hints_enabled: bool = False
        self.handled_text_hint_groups: set[str] = set()
        self.hints_data: dict

    async def disconnect(self, allow_autoreconnect: bool = False) -> None:
        """
        Disconnect the client from the server and reset game state variables.

        :param allow_autoreconnect: Allow the client to auto-reconnect to the server. Defaults to `False`.

        """
        self.auth = None
        self.salvage_locations_map = {}
        self.current_stage_name = ""
        self.visited_stage_names = None
        self.handled_text_hint_groups.clear()
        self.text_hints_enabled = False
        await super().disconnect(allow_autoreconnect)

    async def server_auth(self, password_requested: bool = False) -> None:
        """
        Authenticate with the Archipelago server.

        :param password_requested: Whether the server requires a password. Defaults to `False`.
        """
        if password_requested and not self.password:
            await super().server_auth(password_requested)
            # if os.path.isfile(os.getenv('APPDATA') + "\\Cemu\\log.txt"):
            #     with open(os.getenv('APPDATA') + "\\Cemu\\log.txt") as f:
            #         next(f)
            #         base_addr = "0x" + f.readline().split("0x")[1].split(")")[0]
            #         self.CEMU_BASE_ADDR = int(base_addr, base=16)
            #         
            # else:
            #     logger.info('Enter base address:')
            #     base_addr = await self.console_input()
            #     self.CEMU_BASE_ADDR = int(base_addr, base=16)
            #     
            # self.cemu_sync_task = asyncio.create_task(cemu_sync_task(self), name="CemuSync")
            

    def on_package(self, cmd: str, args: dict[str, Any]) -> None:
        """
        Handle incoming packages from the server.

        :param cmd: The command received from the server.
        :param args: The command arguments.
        """
        if cmd == "Connected":
            self.update_salvage_locations_map()
            self.text_hints_enabled = bool(args["slot_data"].get("text_hints", 0))
            self.handled_text_hint_groups.clear()
            if "death_link" in args["slot_data"]:
                Utils.async_start(self.update_death_link(bool(args["slot_data"]["death_link"])))
            self.hints_data = args["slot_data"].get("hints", {"path": [],"item": {},"barren": [],"location": {}})
            # Request the connected slot's dictionary (used as a set) of visited stages.
            visited_stages_key = AP_VISITED_STAGE_NAMES_KEY_FORMAT % self.slot
            Utils.async_start(self.send_msgs([{"cmd": "Get", "keys": [visited_stages_key]}]))
        elif cmd == "Retrieved":
            requested_keys_dict = args["keys"]
            # Read the connected slot's dictionary (used as a set) of visited stages.
            if self.slot is not None:
                visited_stages_key = AP_VISITED_STAGE_NAMES_KEY_FORMAT % self.slot
                if visited_stages_key in requested_keys_dict:
                    visited_stages = requested_keys_dict[visited_stages_key]
                    # If it has not been set before, the value in the response will be `None`.
                    visited_stage_names = set() if visited_stages is None else set(visited_stages.keys())
                    # If the current stage name is not in the set, send a message to update the dictionary on the
                    # server.
                    current_stage_name = self.current_stage_name
                    if current_stage_name and current_stage_name not in visited_stage_names:
                        visited_stage_names.add(current_stage_name)
                        Utils.async_start(self.update_visited_stages(current_stage_name))
                    self.visited_stage_names = visited_stage_names

    def on_deathlink(self, data: dict[str, Any]) -> None:
        """
        Handle a DeathLink event.

        :param data: The data associated with the DeathLink event.
        """
        super().on_deathlink(data)
        self.give_death_func(self)

    def make_gui(self) -> type["kvui.GameManager"]:
        """
        Initialize the GUI for The Wind Waker HD client.

        :return: The client's GUI.
        """
        ui = super().make_gui()
        ui.base_title = "Archipelago The Wind Waker HD Client " + VERSION_NAME + " (hash: " + VERSION_HASH + ")"
        return ui

    async def update_visited_stages(self, newly_visited_stage_name: str) -> None:
        """
        Update the server's data storage of the visited stage names to include the newly visited stage name.

        :param newly_visited_stage_name: The name of the stage recently visited.
        """
        if self.slot is not None:
            visited_stages_key = AP_VISITED_STAGE_NAMES_KEY_FORMAT % self.slot
            await self.send_msgs(
                [
                    {
                        "cmd": "Set",
                        "key": visited_stages_key,
                        "default": {},
                        "want_reply": False,
                        "operations": [{"operation": "update", "value": {newly_visited_stage_name: True}}],
                    }
                ]
            )

    async def scout_text_hint_group(self, group_key: str) -> None:
        """Create team-visible hints for unchecked locations linked to a game text ID."""
        if not self.text_hints_enabled or group_key in self.handled_text_hint_groups:
            return
        location_ids = []
        if group_key == "korl": # korl group key
            for name in self.hints_data["location"].keys():
                data = LOCATION_TABLE.get(name)
                if data is None or data.code is None:
                    continue
                location_id = TWWHDLocation.get_apid(data.code)
                if location_id in self.missing_locations:
                    location_ids.append(location_id)

        for name in TEXT_HINT_LOCATIONS.get(group_key, []):
            data = LOCATION_TABLE.get(name)
            if data is None or data.code is None:
                continue
            location_id = TWWHDLocation.get_apid(data.code)
            if location_id in self.missing_locations:
                location_ids.append(location_id)
        if location_ids:
            await self.send_msgs(
                [{"cmd": "LocationScouts", "locations": location_ids, "create_as_hint": 2}]
            )
            self.handled_text_hint_groups.add(group_key)

    def update_salvage_locations_map(self) -> None:
        """
        Update the client's mapping of salvage locations to their bitfield bit.

        This is necessary for the client to handle randomized charts correctly.
        """
        self.salvage_locations_map = {}
        for offset in range(49):
            island_name = ISLAND_NUMBER_TO_NAME[offset + 1]
            salvage_bit = ISLAND_NAME_TO_SALVAGE_BIT[island_name]
            shuffled_island_number = offset + 1 # TODO: chart randomizer
            shuffled_island_name = ISLAND_NUMBER_TO_NAME[shuffled_island_number]
            salvage_location_name = f"{shuffled_island_name} - Sunken Treasure"
            self.salvage_locations_map[salvage_location_name] = salvage_bit

    def on_print_json(self, args: dict) -> None:
        if not self.is_uninteresting_item_send(args) and self.forward_message_func:
            self.forward_message_func(self, self.rawjsontotextparser(copy.deepcopy(args["data"])))

        super().on_print_json(args)

def main(*args: str) -> None:
    """
    Run the main async loop for the Wind Waker HD client.

    :param *args: Command line arguments passed to the client.
    """
    Utils.init_logging("The Wind Waker HD Client " + VERSION_NAME + " (hash: " + VERSION_HASH + ")")

    async def _main(connect: Optional[str], password: Optional[str]) -> None:
        ctx = TWWHDContext(connect, password)
        ctx.server_task = asyncio.create_task(server_loop(ctx), name="ServerLoop")
        if gui_enabled:
            ctx.run_gui()
        ctx.run_cli()
        await asyncio.sleep(1)

        await ctx.exit_event.wait()
        # Wake the sync task, if it is currently sleeping, so it can start shutting down when it sees that the
        # exit_event is set.
        ctx.watcher_event.set()
        ctx.server_address = None

        await ctx.shutdown()

        if ctx.sync_task:
            await ctx.sync_task

    parser = get_base_parser()
    parsed_args = parser.parse_args(args)

    import colorama

    colorama.init()
    asyncio.run(_main(parsed_args.connect, parsed_args.password))
    colorama.deinit()
