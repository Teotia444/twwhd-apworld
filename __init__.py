import os
import warnings
import zipfile
from base64 import b64encode
from collections.abc import Mapping
from typing import Any, ClassVar, Iterator, Set

import yaml

from BaseClasses import CollectionState, Item, Location, LocationProgressType
from BaseClasses import ItemClassification as IC
from BaseClasses import MultiWorld, Region, Tutorial
from Options import Toggle
from worlds.AutoWorld import WebWorld, World
from worlds.Files import APPlayerContainer
from worlds.generic.Rules import add_item_rule
from worlds.LauncherComponents import Component, SuffixIdentifier, Type, components, icon_paths, launch

from .Items import ISLAND_NUMBER_TO_CHART_NAME, ITEM_TABLE, TWWHDItem, item_name_groups
from .Locations import LOCATION_TABLE, TWWHDFlag, TWWHDLocation
from .randomizers.Entrances import VANILLA_ENTRANCES_TO_EXITS
from .Options import TWWHDOptions, twwhd_option_groups
from .Presets import twwhd_options_presets
from .randomizers.Charts import ISLAND_NUMBER_TO_NAME, ChartRandomizer
from .randomizers.Dungeons import Dungeon, create_dungeons
from .randomizers.Entrances import ALL_EXITS, BOSS_EXIT_TO_DUNGEON, MINIBOSS_EXIT_TO_DUNGEON, DUNGEON_EXITS, EntranceRandomizer
from .randomizers.ItemPool import generate_itempool
from .randomizers.RequiredBosses import RequiredBossesRandomizer
from .Rules import set_rules

from .Version import VERSION_HASH, VERSION_NAME, VERSION


def run_client(*args: str) -> None:
    """
    Launch the The Wind Waker HD client.

    :param *args: Variable length argument list passed to the client.
    """
    print("Running The Wind Waker HD Client")
    print("Running version " + str(VERSION_NAME) + ", hash is " + str(VERSION_HASH))
    from .TWWHDClient import main

    launch(main, name="TheWindWakerHDClient", args=args)


components.append(
    Component(
        "The Wind Waker HD Client",
        func=run_client,
        component_type=Type.CLIENT,
        file_identifier=SuffixIdentifier(".aptwwhd"),
        icon="The Wind Waker HD",
    )
)
icon_paths["The Wind Waker HD"] = "ap:worlds.twwhd/assets/icon.png"


class TWWHDContainer(APPlayerContainer):
    """
    This class defines the container file for The Wind Waker HD.
    """

    game: str = "The Wind Waker HD"
    patch_file_ending: str = ".aptwwhd"

    def __init__(self, *args: Any, **kwargs: Any) -> None:
        if "data" in kwargs:
            self.data = kwargs["data"]
            del kwargs["data"]

        super().__init__(*args, **kwargs)

    def write_contents(self, opened_zipfile: zipfile.ZipFile) -> None:
        """
        Write the contents of the container file.
        """
        super().write_contents(opened_zipfile)

        # Record the data for the game under the key `plando`.
        for entr, exit in dict.items(self.data["Entrances"]):
            exit_to = exit
            assert [e for e in VANILLA_ENTRANCES_TO_EXITS.keys() if e.find(exit_to) != -1][0], "somehow " + exit_to
            exit_from = ([e for e in VANILLA_ENTRANCES_TO_EXITS.keys() if e.find(exit_to) != -1][0]).split(" -> ")[0]             
            self.data["Entrances"][entr] = str(exit_to + " from " + exit_from)        

        opened_zipfile.writestr("plando", (bytes(yaml.safe_dump(self.data, sort_keys=False), "utf-8")))        


class TWWHDWeb(WebWorld):
    """
    This class handles the web interface for The Wind Waker HD.

    The web interface includes the setup guide and the options page for generating YAMLs.
    """

    tutorials = [
        Tutorial(
            "Multiworld Setup Guide",
            "A guide to setting up the Archipelago The Wind Waker software on your computer.",
            "English",
            "setup_en.md",
            "setup/en",
            ["tanjo3", "Lunix"],
        ),
        Tutorial(
            "Multiworld Setup Guide",
            "A guide to setting up the Archipelago The Wind Waker software on your computer.",
            "Français",
            "setup_fr.md",
            "setup/fr",
            ["mobby45"]
        )
    ]
    theme = "ocean"
    options_presets = twwhd_options_presets
    option_groups = twwhd_option_groups
    rich_text_options_doc = True


class TWWHDWorld(World):
    """
    Legend has it that whenever evil has appeared, a hero named Link has arisen to defeat it. The legend continues on
    the surface of a vast and mysterious sea as Link sets sail in his most epic, awe-inspiring adventure yet. Aided by a
    magical conductor's baton called the Wind Waker, he will face unimaginable monsters, explore puzzling dungeons, and
    meet a cast of unforgettable characters as he searches for his kidnapped sister.
    """

    options_dataclass = TWWHDOptions
    options: TWWHDOptions

    game: ClassVar[str] = "The Wind Waker HD"
    topology_present: bool = True

    item_name_to_id: ClassVar[dict[str, int]] = {
        name: TWWHDItem.get_apid(data.code) for name, data in ITEM_TABLE.items() if data.code is not None
    }
    location_name_to_id: ClassVar[dict[str, int]] = {
        name: TWWHDLocation.get_apid(data.code) for name, data in LOCATION_TABLE.items() if data.code is not None
    }

    item_name_groups: ClassVar[dict[str, set[str]]] = item_name_groups

    required_client_version: tuple[int, int, int] = (0, 5, 1)

    web: ClassVar[TWWHDWeb] = TWWHDWeb()

    origin_region_name: str = "The Great Sea"

    create_items = generate_itempool

    logic_rematch_bosses_skipped: bool
    logic_in_swordless_mode: bool
    logic_in_required_bosses_mode: bool
    logic_obscure_1: bool
    logic_obscure_2: bool
    logic_obscure_3: bool
    logic_precise_1: bool
    logic_precise_2: bool
    logic_precise_3: bool
    logic_tuner_logic_enabled: bool
    hints: dict # for outputting hints

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)

        self.progress_locations: set[str] = set()
        self.nonprogress_locations: set[str] = set()

        self.dungeon_local_item_names: set[str] = set()
        self.dungeon_specific_item_names: set[str] = set()
        self.dungeons: dict[str, Dungeon] = {}

        self.item_classification_overrides: dict[str, IC] = {}

        self.useful_pool: list[str] = []
        self.filler_pool: list[str] = []

        self.charts = ChartRandomizer(self)
        self.entrances = EntranceRandomizer(self)
        self.boss_reqs = RequiredBossesRandomizer(self)
        self.hints = {}

    def _determine_item_classification_overrides(self) -> None:
        """
        Determine item classification overrides. The classification of an item may be affected by which options are
        enabled or disabled.
        """
        options = self.options
        item_classification_overrides = self.item_classification_overrides

        # Override certain items to be filler depending on user options.
        # TODO: Calculate filler items dynamically
        override_as_filler = []
        if not options.progression_dungeons:
            override_as_filler.extend(item_name_groups["Small Keys"] | item_name_groups["Big Keys"])
            override_as_filler.extend(("Command Melody", "Earth God's Lyric", "Wind God's Aria"))
        if not options.progression_short_sidequests:
            override_as_filler.extend(("Maggie's Letter", "Moblin's Letter"))
        if not (options.progression_short_sidequests or options.progression_long_sidequests):
            override_as_filler.append("Progressive Picto Box")
        if not options.progression_spoils_trading:
            override_as_filler.append("Spoils Bag")
        if not options.progression_triforce_charts:
            override_as_filler.extend(item_name_groups["Triforce Charts"])
        if not options.progression_treasure_charts:
            override_as_filler.extend(item_name_groups["Treasure Charts"])
        if not options.progression_misc:
            override_as_filler.extend(item_name_groups["Tingle Statues"])

        for item_name in override_as_filler:
            item_classification_overrides[item_name] = IC.filler

        # Override certain items to be useful depending on user options.
        # TODO: Calculate useful items dynamically
        override_as_useful = []
        if not options.progression_big_octos_gunboats:
            override_as_useful.append("Progressive Quiver")
        if options.sword_mode in ("swords_optional", "swordless"):
            override_as_useful.append("Progressive Sword")

        for item_name in override_as_useful:
            item_classification_overrides[item_name] = IC.useful

    def _determine_progress_and_nonprogress_locations(self) -> tuple[set[str], set[str]]:
        """
        Determine which locations are progress and nonprogress in the world based on the player's options.

        :return: A tuple of two sets, the first containing the names of the progress locations and the second containing
        the names of the nonprogress locations.
        """

        def add_flag(option: Toggle, flag: TWWHDFlag) -> TWWHDFlag:
            return flag if option else TWWHDFlag.ALWAYS

        options = self.options

        enabled_flags = TWWHDFlag.ALWAYS
        enabled_flags |= add_flag(options.progression_dungeons, TWWHDFlag.DUNGEON | TWWHDFlag.BOSS)
        enabled_flags |= add_flag(options.progression_tingle_chests, TWWHDFlag.TNGL_CT)
        enabled_flags |= add_flag(options.progression_dungeon_secrets, TWWHDFlag.DG_SCRT)
        enabled_flags |= add_flag(options.progression_puzzle_secret_caves, TWWHDFlag.PZL_CVE)
        enabled_flags |= add_flag(options.progression_combat_secret_caves, TWWHDFlag.CBT_CVE)
        enabled_flags |= add_flag(options.progression_savage_labyrinth, TWWHDFlag.SAVAGE)
        enabled_flags |= add_flag(options.progression_great_fairies, TWWHDFlag.GRT_FRY)
        enabled_flags |= add_flag(options.progression_short_sidequests, TWWHDFlag.SHRT_SQ)
        enabled_flags |= add_flag(options.progression_long_sidequests, TWWHDFlag.LONG_SQ)
        enabled_flags |= add_flag(options.progression_spoils_trading, TWWHDFlag.SPOILS)
        enabled_flags |= add_flag(options.progression_minigames, TWWHDFlag.MINIGME)
        enabled_flags |= add_flag(options.progression_battlesquid, TWWHDFlag.SPLOOSH)
        enabled_flags |= add_flag(options.progression_free_gifts, TWWHDFlag.FREE_GF)
        enabled_flags |= add_flag(options.progression_mail, TWWHDFlag.MAILBOX)
        enabled_flags |= add_flag(options.progression_platforms_rafts, TWWHDFlag.PLTFRMS)
        enabled_flags |= add_flag(options.progression_submarines, TWWHDFlag.SUBMRIN)
        enabled_flags |= add_flag(options.progression_eye_reef_chests, TWWHDFlag.EYE_RFS)
        enabled_flags |= add_flag(options.progression_big_octos_gunboats, TWWHDFlag.BG_OCTO)
        enabled_flags |= add_flag(options.progression_expensive_purchases, TWWHDFlag.XPENSVE)
        enabled_flags |= add_flag(options.progression_island_puzzles, TWWHDFlag.ISLND_P)
        enabled_flags |= add_flag(options.progression_misc, TWWHDFlag.MISCELL)

        progress_locations: set[str] = set()
        nonprogress_locations: set[str] = set()
        for location, data in LOCATION_TABLE.items():
            if data.flags & enabled_flags == data.flags:
                progress_locations.add(location)
            else:
                nonprogress_locations.add(location)
        assert progress_locations.isdisjoint(nonprogress_locations)

        return progress_locations, nonprogress_locations

    @staticmethod
    def _get_classification_name(classification: IC) -> str:
        """
        Return a string representation of the item's highest-order classification.

        :param classification: The item's classification.
        :return: A string representation of the item's highest classification. The order of classification is
        progression > trap > useful > filler.
        """

        if IC.progression in classification:
            return "progression"
        elif IC.trap in classification:
            return "trap"
        elif IC.useful in classification:
            return "useful"
        else:
            return "filler"

    def generate_early(self) -> None:
        """
        Run before any general steps of the MultiWorld other than options.
        """
        options = self.options

        # Only randomize secret cave inner entrances if both puzzle secret caves and combat secret caves are enabled.
        if not (options.progression_puzzle_secret_caves and options.progression_combat_secret_caves):
            options.randomize_secret_cave_inner_entrances.value = False

        # Determine which locations are progression and which are not from options.
        self.progress_locations, self.nonprogress_locations = self._determine_progress_and_nonprogress_locations()

        for dungeon_item in ["randomize_smallkeys", "randomize_bigkeys", "randomize_mapcompass"]:
            option = getattr(options, dungeon_item)
            if option == "local":
                options.local_items.value |= self.item_name_groups[option.item_name_group]
            elif option.in_dungeon:
                self.dungeon_local_item_names |= self.item_name_groups[option.item_name_group]
                if option == "dungeon":
                    self.dungeon_specific_item_names |= self.item_name_groups[option.item_name_group]
                else:
                    options.local_items.value |= self.dungeon_local_item_names

        # Resolve logic options and set them onto the world instance for faster lookup in logic rules.
        self.logic_rematch_bosses_skipped = bool(options.skip_rematch_bosses.value)
        self.logic_in_swordless_mode = options.sword_mode in ("swords_optional", "swordless")
        self.logic_in_required_bosses_mode = bool(options.required_bosses.value)
        self.logic_obscure_3 = options.logic_obscurity == "very_hard"
        self.logic_obscure_2 = self.logic_obscure_3 or options.logic_obscurity == "hard"
        self.logic_obscure_1 = self.logic_obscure_2 or options.logic_obscurity == "normal"
        self.logic_precise_3 = options.logic_precision == "very_hard"
        self.logic_precise_2 = self.logic_precise_3 or options.logic_precision == "hard"
        self.logic_precise_1 = self.logic_precise_2 or options.logic_precision == "normal"

        # Determine any item classification overrides based on user options.
        self._determine_item_classification_overrides()

    def create_regions(self) -> None:
        """
        Create and connect regions for the The Wind Waker HD world.

        This method first randomizes the charts and picks the required bosses if these options are enabled.
        It then loops through all the world's progress locations and creates the locations, assigning dungeon locations
        to their respective dungeons.
        Finally, the flags for sunken treasure locations are updated as appropriate, and the entrances are randomized
        if that option is enabled.
        """
        multiworld = self.multiworld
        player = self.player
        options = self.options

        # "The Great Sea" region contains all locations that are not in a randomizable region.
        great_sea_region = Region("The Great Sea", player, multiworld)
        multiworld.regions.append(great_sea_region)

        # Add all randomizable regions.
        for _exit in ALL_EXITS:
            multiworld.regions.append(Region(_exit.unique_name, player, multiworld))

        # Set up sunken treasure locations, randomizing the charts if necessary.
        self.charts.setup_progress_sunken_treasure_locations()

        # Select required bosses.
        if options.required_bosses:
            self.boss_reqs.randomize_required_bosses()
            self.progress_locations -= self.boss_reqs.banned_locations
            self.nonprogress_locations |= self.boss_reqs.banned_locations

        # Create the dungeon classes.
        create_dungeons(self)

        # Assign each location to their region.
        # Progress locations are sorted for deterministic results.
        for location_name in sorted(self.progress_locations):
            data = LOCATION_TABLE[location_name]

            region = self.get_region(data.region)
            location = TWWHDLocation(player, location_name, region, data)

            # Additionally, assign dungeon locations to the appropriate dungeon.

            if region.name in self.dungeons:
                location.dungeon = self.dungeons[region.name]
            elif region.name in [exit.unique_name for exit in DUNGEON_EXITS]:
                exit = [exit for exit in DUNGEON_EXITS if exit.unique_name == region.name][0]
                location.dungeon = self.dungeons[exit.zone_name]
            elif region.name in MINIBOSS_EXIT_TO_DUNGEON and not options.randomize_miniboss_entrances:
                location.dungeon = self.dungeons[MINIBOSS_EXIT_TO_DUNGEON[region.name]]
            elif region.name in BOSS_EXIT_TO_DUNGEON and not options.randomize_boss_entrances:
                location.dungeon = self.dungeons[BOSS_EXIT_TO_DUNGEON[region.name]]
            elif location.name in [
                "Forsaken Fortress - Phantom Ganon",
                "Forsaken Fortress - Chest Outside Upper Jail Cell",
                "Forsaken Fortress - Chest Inside Lower Jail Cell",
                "Forsaken Fortress - Chest Guarded by Bokoblin",
                "Forsaken Fortress - Chest on Bed",
            ]:
                location.dungeon = self.dungeons["Forsaken Fortress"]
            region.locations.append(location)

        # Correct the flags of the sunken treasure locations if the charts are randomized.
        self.charts.update_chart_location_flags()

        # Connect the regions in the multiworld. Randomize entrances to exits if the option is set.
        self.entrances.randomize_entrances()

    def set_rules(self) -> None:
        """
        Set access and item rules on locations.
        """
        # Set the access rules for all progression locations.
        set_rules(self)

        # Ban the Bait Bag slot from having bait.
        # Beedle's shop does not work correctly if the same item is in multiple slots in the same shop.
        if "Great Sea - Beedle Shop 20 Rupee Item" in self.progress_locations:
            beedle_20 = self.get_location("Great Sea - Beedle Shop 20 Rupee Item")
            add_item_rule(beedle_20, lambda item: item.name not in ["All-Purpose Bait", "Hyoi Pear"])

        # For the same reason, the same item should not appear more than once on the Rock Spire Isle shop ship.
        # All non-TWWHD items use the same item (Father's Letter), so at most one non-TWWHD item can appear in the shop.
        # The rest must be (unique, but not necessarily local) TWWHD items.
        locations = [f"Rock Spire Isle - Beedle {v} Rupee Item" for v in [500, 950, 900]]
        if all(loc in self.progress_locations for loc in locations):
            rock_spire_shop_ship_locations = [self.get_location(location_name) for location_name in locations]

            for i in range(len(rock_spire_shop_ship_locations)):
                curr_loc = rock_spire_shop_ship_locations[i]
                other_locs = rock_spire_shop_ship_locations[:i] + rock_spire_shop_ship_locations[i + 1:]

                add_item_rule(
                    curr_loc,
                    lambda item, locations=other_locs: (
                        item.game == "The Wind Waker HD"
                        and all(location.item is None or item.name != location.item.name for location in locations)
                    )
                    or (
                        item.game != "The Wind Waker HD"
                        and all(
                            location.item is None or location.item.game == "The Wind Waker HD" for location in locations
                        )
                    ),
                )

    @classmethod
    def stage_set_rules(cls, multiworld: MultiWorld) -> None:
        """
        Class method used to modify the rules for The Wind Waker dungeon locations.

        :param multiworld: The MultiWorld.
        """
        from .randomizers.Dungeons import modify_dungeon_location_rules

        # Set additional rules on dungeon locations as necessary.
        modify_dungeon_location_rules(multiworld)

    @classmethod
    def stage_pre_fill(cls, multiworld: MultiWorld) -> None:
        """
        Class method used to correctly place dungeon items for The Wind Waker worlds.

        :param multiworld: The MultiWorld.
        """
        from .randomizers.Dungeons import fill_dungeons_restrictive

        fill_dungeons_restrictive(multiworld)

    def post_fill(self) -> None:
        multiworld: MultiWorld = self.multiworld
        # Create hints
        hints_pool = {
            "path": {},
            "item": {},
            "barren": [],
            "location": {}
        }

        REGIONS_TO_ZONE = {name.unique_name : name.zone_name for name in ALL_EXITS}
        REGIONS_TO_ZONE |= MINIBOSS_EXIT_TO_DUNGEON
        REGIONS_TO_ZONE |= BOSS_EXIT_TO_DUNGEON
        
        REGIONS_TO_ZONE["The Great Sea"] = "The Great Sea"
        REGIONS_TO_ZONE["Cliff Plateau Cave Past Wooden Barrier"] = "Cliff Plateau" # somehow no one fetches it in the list
        def region_to_zone(region: str):
            return REGIONS_TO_ZONE[region] if region in REGIONS_TO_ZONE else region

        # PATH HINTS
        required = [location for location in multiworld.get_filled_locations(self.player) if location.item.advancement]
        
        def find_linked_region_sphere(loc:Location)->Region:
            state = CollectionState(multiworld)
            while not loc.can_reach(state):
                location : Location = self.random.choice(multiworld.get_reachable_locations(state))
                state.collect(location.item, True, location) # give the iterator random checks it could do until it can finally reach the location chosen
            if len(state.locations_checked)==0:
                return None
            while loc.can_reach(state):
                location : Location = self.random.choice(list(state.locations_checked)) # remove random locations until we can't reach our goal. this means the location we removed had to be a path 
                state.remove(location.item)
                state.locations_checked.remove(location)
                removed_one_loc = True
                iter_loc = list(state.locations_checked)
                while removed_one_loc:
                    removed_one_loc = False
                    for subsequent_locations in iter_loc:
                        if not subsequent_locations.can_reach(state):
                            state.remove(subsequent_locations.item)
                            state.locations_checked.remove(subsequent_locations)
                            removed_one_loc = True
                    iter_loc = list(state.locations_checked)    
                if not loc.can_reach(state):
                    return location.parent_region
            return None
        
        for i in range(self.options.path_hints):
            if len(required) == 0:
                warnings.warn("Not enough path locations found, only "+ str(i) +" path hints were generated ")
                break
            loc_try = self.random.choice(required)
            # try required bosses first
            for boss_loc in self.boss_reqs.required_boss_item_locations:
                if region_to_zone(multiworld.get_location(boss_loc, self.player).parent_region.name) in hints_pool["path"]:
                    continue
                else:
                    loc_try = multiworld.get_location(boss_loc, self.player)
                    break
            retry = 15
            while region_to_zone(loc_try.parent_region.name) in hints_pool["path"]:
                # print("tried "+loc_try)
                retry -= 1
                loc_try = self.random.choice(required)
                if retry < 0: 
                    warnings.warn("Tried generating path hints but failed to find a location that was not hinted already! only " + str(i) + " path hints were created")
                    loc_try = "INVALID"
                    break
            if loc_try == "INVALID":
                break
            if region_to_zone(loc_try.parent_region.name) not in hints_pool["path"]:
                linked_reg = find_linked_region_sphere(loc_try)
                if linked_reg is None:
                    hints_pool["path"][region_to_zone(loc_try.parent_region.name)] = {
                        "from": "Starting inventory",
                        "from_player":self.player_name
                    }
                else:
                    hints_pool["path"][region_to_zone(loc_try.parent_region.name)] = {
                        "from": (region_to_zone(linked_reg.name)),
                        "from_player":multiworld.get_player_name(linked_reg.player)
                    }
            # print(loc_try)
            required = [lc for lc in required if lc.parent_region.name != loc_try]

        # ITEM HINTS
        required = [location for location in multiworld.get_filled_locations(self.player) if location.item.advancement]
        possible_item_hints = [loc for loc in required if region_to_zone(loc.parent_region.name) and
                               loc.item.name != region_to_zone(loc.parent_region.name) + " Small Key"
                               and loc.item.name != region_to_zone(loc.parent_region.name) + " Big Key"
                               and loc.item.name != region_to_zone(loc.parent_region.name) + " Dungeon Map" 
                               and loc.item.name != region_to_zone(loc.parent_region.name) + " Compass"]
        for i in range(self.options.item_hints):
            if len(possible_item_hints) == 0:
                warnings.warn("Not enough item locations found, only "+ str(i) +" item hints were generated ")
                break
            # take a progressive location
            loc_try = self.random.choice(possible_item_hints)
            retry = 15
            while region_to_zone(loc_try.parent_region.name) in hints_pool["item"].keys():
                # print("tried "+loc_try.name)
                retry -= 1
                loc_try = self.random.choice(possible_item_hints)
                if retry < 0: 
                    warnings.warn("Tried generating item hints but failed to find a location that was not hinted already! only " + str(i) + " item hints were created")
                    loc_try = "INVALID"
                    break
            if loc_try == "INVALID":
                break
            if region_to_zone(loc_try.parent_region.name) not in hints_pool["item"].keys():
                hints_pool["item"][region_to_zone(loc_try.parent_region.name)] = {
                    "player_name": self.multiworld.get_player_name(loc_try.item.player),
                    "item": loc_try.item.name,
                    "classification": self._get_classification_name(loc_try.item.classification)
                }
            possible_item_hints.remove(loc_try)

        # BARREN HINTS
        junk_locs = [loc for loc in multiworld.get_locations(self.player) if not loc.item.advancement]
        barren_regions = [region.name for region in self.get_regions() if set(region.locations).issubset(self.multiworld.get_filled_locations(self.player)) and len(region.locations) > 0 # don't hint something not in the settings
                          and set(junk_locs).issuperset(region.locations) 
                          and (region_to_zone(region.name) in self.boss_reqs.required_dungeons or region_to_zone(region.name) not in self.dungeons.keys())] # prevent hinting a dead dungeon
        for i in range(self.options.barren_hints):
            if len(barren_regions) == 0:
                warnings.warn("Not enough barren locations found, only "+ str(i) +" barren hints were generated ")
                break
            # take a progressive location
            region_try = self.random.choice(barren_regions)
            retry = 15
            while region_try in hints_pool["barren"]:
                #print("tried "+region_try)
                retry -= 1
                region_try = self.random.choice(barren_regions)
                if retry < 0: 
                    warnings.warn("Tried generating barren hints but failed to find a location that was not hinted already! only " + str(i) + " barren hints were created")
                    region_try = "INVALID"
                    break
            if region_try == "INVALID":
                break
            if region_try not in hints_pool["barren"]:
                hints_pool["barren"].append(region_try)
            barren_regions.remove(region_try)

        # LOCATION HINTS
        for i in range(self.options.location_hints):
            loc_try = self.random.choice(multiworld.get_filled_locations(self.player)).name
            # print("tried "+loc_try)
            retry = 15
            while loc_try in hints_pool["location"].keys():
                retry -= 1
                loc_try = self.random.choice(multiworld.get_filled_locations(self.player)).name
                # print("tried "+loc_try)
                if retry < 0: 
                    warnings.warn("Tried generating location hints but failed to find a location that was not hinted already! only " + str(i) + " location hints were created")
                    loc_try = "INVALID"
                    break
            if loc_try == "INVALID":
                break
            if loc_try not in hints_pool["location"].keys():
                loc = multiworld.get_location(loc_try, self.player)
                hints_pool["location"][loc.name] = {
                    "player_name": self.multiworld.get_player_name(loc.item.player),
                    "item": loc.item.name,
                    "classification": self._get_classification_name(loc.item.classification)
                }
        self.hints = hints_pool

    def generate_output(self, output_directory: str) -> None:
        """
        Create the output APTWWHD file that is used to randomize the game.

        :param output_directory: The output directory for the APTWWHD file.
        """
        multiworld = self.multiworld
        player = self.player

        # Determine the current arrangement for charts.
        # Create a list where the original island number is the index, and the value is the new island number.
        # Without randomized charts, this array would be just an ordered list of the numbers 1 to 49.
        # With randomized charts, the new island number is where the chart for the original island now leads.
        chart_name_to_island_number = {
            chart_name: island_number for island_number, chart_name in self.charts.island_number_to_chart_name.items()
        }
        charts_mapping: list[int] = []
        for i in range(1, 49 + 1):
            original_chart_name = ISLAND_NUMBER_TO_CHART_NAME[i]
            new_island_number = chart_name_to_island_number[original_chart_name]
            charts_mapping.append(new_island_number)

        # Output seed name and slot number to seed RNG in randomizer client.
        output_data = {
            "Version": list(VERSION),
            "Seed": multiworld.seed_name,
            "Slot": player,
            "Name": self.player_name,
            "Options": self.options.get_output_dict(),
            "Required Bosses": self.boss_reqs.required_boss_item_locations,
            "Locations": {},
            "Entrances": {},
            "Charts": charts_mapping,
            "Excluded": []
        }

        # Output which item has been placed at each location.
        output_locations = output_data["Locations"]
        locations = multiworld.get_locations(player)
        for location in locations:
            if location.progress_type == LocationProgressType.EXCLUDED:
                output_data["Excluded"].append(location.name)
            if location.name != "Defeat Ganondorf":
                if location.item:
                    item_info = {
                        "player": location.item.player,
                        "player_name": self.multiworld.get_player_name(location.item.player),
                        "name": location.item.name,
                        "game": location.item.game,
                        "classification": self._get_classification_name(location.item.classification),
                    }
                else:
                    item_info = {"name": "Nothing", "game": "The Wind Waker HD", "classification": "filler"}
                output_locations[location.name] = item_info

        # Output the mapping of entrances to exits.
        output_entrances = output_data["Entrances"]
        for zone_entrance, zone_exit in self.entrances.done_entrances_to_exits.items():
            output_entrances[zone_entrance.entrance_name] = zone_exit.unique_name
        output_data["Hints"] = self.hints
        # Output the plando details to file.
        apTWWHD = TWWHDContainer(
            path=os.path.join(
                output_directory, f"{multiworld.get_out_file_name_base(player)}{TWWHDContainer.patch_file_ending}"
            ),
            player=player,
            player_name=self.player_name,
            data=output_data,
        )
        apTWWHD.write()

    def extend_hint_information(self, hint_data: dict[int, dict[int, str]]) -> None:
        """
        Fill in additional information text into locations, displayed when hinted.

        :param hint_data: A dictionary of mapping a player ID to a dictionary mapping location IDs to the extra hint
        information text. This dictionary should be modified as a side-effect of this method.
        """
        # Create a mapping of island names to numbers for sunken treasure hints.
        island_name_to_number = {v: k for k, v in ISLAND_NUMBER_TO_NAME.items()}

        hint_data[self.player] = {}
        for location in self.multiworld.get_locations(self.player):
            if location.address is not None and location.item is not None:
                # Regardless of ER settings, always hint at the outermost entrance for every "interior" location.
                zone_exit = self.entrances.get_zone_exit_for_item_location(location.name)
                if zone_exit is not None:
                    outermost_entrance = self.entrances.get_outermost_entrance_for_exit(zone_exit)
                    assert outermost_entrance is not None and outermost_entrance.island_name is not None
                    hint_data[self.player][location.address] = outermost_entrance.island_name

                # Hint at which chart leads to the sunken treasure for these locations.
                if location.name.endswith(" - Sunken Treasure"):
                    island_name = location.name.removesuffix(" - Sunken Treasure")
                    island_number = island_name_to_number[island_name]
                    chart_name = self.charts.island_number_to_chart_name[island_number]
                    hint_data[self.player][location.address] = chart_name

    def create_item(self, name: str) -> TWWHDItem:
        """
        Create an item for this world type and player.

        :param name: The name of the item to create.
        :raises KeyError: If an invalid item name is provided.
        """
        if name in ITEM_TABLE:
            return TWWHDItem(name, self.player, ITEM_TABLE[name], self.item_classification_overrides.get(name))
        raise KeyError(f"Invalid item name: {name}")

    def get_filler_item_name(self, strict: bool = True) -> str:
        """
        This method is called when the item pool needs to be filled with additional items to match the location count.

        :param strict: Whether the item should be one strictly classified as filler. Defaults to `True`.
        :return: The name of a filler item from this world.
        """
        # If there are still useful items to place, place those first.
        if not strict and len(self.useful_pool) > 0:
            return self.useful_pool.pop()

        # If there are still vanilla filler items to place, place those first.
        if len(self.filler_pool) > 0:
            return self.filler_pool.pop()

        # Use the same weights for filler items used in the base randomizer.
        filler_consumables = ["Yellow Rupee", "Red Rupee", "Purple Rupee", "Joy Pendant"]
        filler_weights = [3, 7, 10, 3]
        if not strict:
            filler_consumables.append("Orange Rupee")
            filler_weights.append(15)
        return self.multiworld.random.choices(filler_consumables, weights=filler_weights, k=1)[0]

    def get_pre_fill_items(self) -> list[Item]:
        """
        Return items that need to be collected when creating a fresh `all_state` but don't exist in the multiworld's
        item pool.

        :return: A list of pre-fill items.
        """
        res = []
        if self.dungeon_local_item_names:
            for dungeon in self.dungeons.values():
                for item in dungeon.all_items:
                    if item.name in self.dungeon_local_item_names:
                        res.append(item)
        return res

    def fill_slot_data(self) -> Mapping[str, Any]:
        """
        Return the `slot_data` field that will be in the `Connected` network package.

        This is a way the generator can give custom data to the client.
        The client will receive this as JSON in the `Connected` response.

        :return: A dictionary to be sent to the client when it connects to the server.
        """
        slot_data = self.options.get_slot_data_dict()

        # Add entrances to `slot_data`. This is the same data that is written to the .apTWWHD file.
        entrances = {
            zone_entrance.entrance_name: zone_exit.unique_name
            for zone_entrance, zone_exit in self.entrances.done_entrances_to_exits.items()
        }
        slot_data["entrances"] = entrances
        slot_data["hints"] = self.hints
        
        return slot_data
