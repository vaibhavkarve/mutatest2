"""The command line interface.

This module defines the entry point for running ``mutatest2`` from the command line and the full
main trial routine - clean trials, mutations trials, reporting results.
"""

import argparse
import configparser
import contextlib
import importlib.metadata
import itertools
import logging
import os
import re
import shlex
import shutil
import signal
import sys
import tomllib
import uuid
from collections.abc import Callable, Iterable, Mapping, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from textwrap import dedent
from typing import Any, Final, NamedTuple

import mutatest2
from mutatest2 import cache, pytest_plugin, report, resume, run, selection, transformers
from mutatest2.report import DisplayResults, ReportedMutants
from mutatest2.run import Config, MutantTrialResult, ResultsSummary
from mutatest2.transformers import MutationOpSet

LOGGER: logging.Logger = logging.getLogger(__name__)
FORMAT: Final[str] = "%(asctime)s: %(message)s"
# The environment variable with more options for pytest.
PYTEST_OPTIONS: Final[str] = "PYTEST_ADDOPTS"

# A plugin for pytest that stands alone in its folder, so that the folder can go on PYTHONPATH.
EXIT_PLUGIN: Final[str] = "mutatest2_exit_plugin"
PLUGIN_FOLDER: Final[Path] = Path(__file__).parent / "_plugin"
DEBUG_FORMAT: Final[str] = "%(asctime)s - %(name)s - %(levelname)s - %(message)s"
HOMEPAGE: Final[str] = "https://vaibhavkarve.github.io/mutatest2/"


class SettingsFile(NamedTuple):
    """Container for settings file in ini or cfg parsing format."""

    path: Path
    sections: list[str]  # hierarchy of keys to search


# The file for settings, which go in its [tool.mutatest2] table.
PYPROJECT_FILE: Final[Path] = Path("pyproject.toml")

# SETTINGS_FILES is the search hierarchy for the older configuration files. They are only used if
# there are no settings in PYPROJECT_FILE, and version 6 will no longer read them.
SETTINGS_FILES: Final[list[SettingsFile]] = [
    SettingsFile(Path("mutatest2.ini"), ["mutatest2"]),
    SettingsFile(Path("setup.cfg"), ["mutatest2", "tool:mutatest2"]),
]


# Environment variables that --cleanenv leaves in place. The tests need them to start, and they
# don't normally hold secrets.
SAFE_VARIABLES: Final[frozenset[str]] = frozenset(
    """
    PATH HOME USER LOGNAME LANG LANGUAGE TERM TZ TMPDIR TEMP TMP LD_LIBRARY_PATH DYLD_LIBRARY_PATH
    VIRTUAL_ENV CONDA_PREFIX PYTHONHOME PYTHONPATH PYTHONPYCACHEPREFIX PYTHONDONTWRITEBYTECODE
    PYTHONHASHSEED PYTHONIOENCODING PYTHONUTF8 PYTHONWARNINGS PYTEST_ADDOPTS
    APPDATA COMSPEC LOCALAPPDATA NUMBER_OF_PROCESSORS PATHEXT PROCESSOR_ARCHITECTURE PROGRAMDATA
    SYSTEMDRIVE SYSTEMROOT USERPROFILE WINDIR
    """.split()
)


class RunMode(NamedTuple):
    """Running mode choices. This translate the ``-m`` argument into valid ``Config`` options."""

    mode: str

    @property
    def break_on_detection(self) -> bool:
        """Whether to leave a location after a detected mutation."""
        return self.mode in ["d", "sd"]

    @property
    def break_on_survival(self) -> bool:
        """Whether to leave a location after a surviving mutation."""
        return self.mode in ["s", "sd"]

    @property
    def break_on_error(self) -> bool:
        """Whether to leave a location after an error."""
        # Set to TRUE for the cli as a default, may add CLI control options later
        return True

    @property
    def break_on_unknown(self) -> bool:
        """Whether to leave a location after an unknown result."""
        # Set to TRUE for the cli as a default, may add CLI control options later
        return True

    @property
    def break_on_timeout(self) -> bool:
        """Whether to leave a location after a timeout."""
        # Set to TRUE for the cli as a default, may add CLI control options later
        return True


class TrialTimes(NamedTuple):
    """Container for trial run times used in summary report."""

    clean_trial_1: timedelta
    # None, because the tests don't run again after the trials. This goes away in 6.0.0.
    clean_trial_2: timedelta | None
    mutation_trials: timedelta


def number_of_locations(text: str) -> int | str:
    """Check the value of ``--nlocations``.

    Args:
        text: the value from the command line or the settings

    Returns:
        A whole number, a percentage such as ``25%``, or ``all``

    Raises:
        ArgumentTypeError: if it is none of these, or not in the range.
    """
    text = text.strip().lower()
    if text == "all":
        return text
    try:
        if text.endswith("%"):
            if 0 < float(text.removesuffix("%")) <= 100:
                return text
        elif int(text) > 0:
            return int(text)
    except ValueError:
        pass
    raise argparse.ArgumentTypeError(
        "must be a non-zero positive integer, a percentage such as 25%, or all"
    )


def percentage_of_locations(nlocations: int | str) -> float | None:
    """Get the percentage from the value of ``--nlocations``.

    Args:
        nlocations: the value that ``number_of_locations`` returns

    Returns:
        The percentage, or None if the value is a number of locations
    """
    if isinstance(nlocations, int):
        return None
    return 100 if nlocations == "all" else float(nlocations.removesuffix("%"))


class PositiveIntegerAction(argparse.Action):
    """Custom action for ensuring positive integers in number of trials."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        """Store the value, or stop with an error if it is not positive."""
        if values <= 0:
            parser.error(f"{option_string} must be a non-zero positive integer.")

        setattr(namespace, self.dest, values)


def get_constrained_float_action(
    min_val: float | None = None, max_val: float | None = None
) -> type[argparse.Action]:
    """Create an argparse action that only accepts floats in a range.

    Args:
        min_val: the smallest value to accept, defaults to no limit
        max_val: the largest value to accept, defaults to no limit

    Returns:
        The action class
    """

    class ConstrainedFloatAction(argparse.Action):
        """Custom action for ensuring floats arguments meet these."""

        def __call__(
            self,
            parser: argparse.ArgumentParser,
            namespace: argparse.Namespace,
            values: Any,
            option_string: str | None = None,
        ) -> None:
            """Store the value, or stop with an error if it is out of range."""
            if min_val is not None and values < min_val:
                parser.error(f"{option_string} must be no smaller than {min_val}.")
            if max_val is not None and values > max_val:
                parser.error(f"{option_string} must be no greater than {max_val}.")

            setattr(namespace, self.dest, values)

    return ConstrainedFloatAction


class ValidCategoryAction(argparse.Action):
    """Custom action to ensure only valid categories are used for only/skip listing."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: Any,
        option_string: str | None = None,
    ) -> None:
        """Store the categories, or stop with an error if one is not valid."""
        if len(values) > 0:
            valid_categories: set[str] = {
                m.category for m in transformers.get_compatible_operation_sets()
            }
            values_set: set[str] = set(values)

            if not values_set.issubset(valid_categories):
                parser.error(
                    f"{option_string} must only hold valid categories. Use --help to see options."
                )

        setattr(namespace, self.dest, values)


class SurvivingMutantException(Exception):
    """Exception for surviving mutations."""


class ParserActionMap(NamedTuple):
    """Container for parser mappings used in ConfigParsing with CLI args."""

    actions: dict[str, str]
    action_types: dict[Any, list[str]]


####################################################################################################
# COMMAND LINE OUTPUTS AND PARSER DEFINITION
####################################################################################################


def cli_parser() -> argparse.ArgumentParser:
    """CLI argument parser.

    Returns:
        The ArgumentParser
    """
    parser: argparse.ArgumentParser = argparse.ArgumentParser(
        prog="mutatest2",
        description=("Python mutation testing. mutatest2 will manipulate local __pycache__ files."),
        formatter_class=argparse.RawTextHelpFormatter,
        epilog=cli_epilog(),
    )
    parser.add_argument(
        "-k",
        "--skip",
        type=str,
        action=ValidCategoryAction,
        nargs="*",
        default=[],
        metavar="STR",
        help="Mutation categories to skip for trials. (default: empty list)",
    )
    parser.add_argument(
        "-e",
        "--exclude",
        type=lambda x: Path(x).resolve(),
        action="append",
        default=[],
        metavar="PATH",
        help="Path to a .py file or a folder to exclude, multiple -e entries supported. "
        "(default: None)",
    )
    parser.add_argument(
        "-m",
        "--mode",
        choices=["f", "s", "d", "sd"],
        default="s",
        type=str,  # can't lambda format this to RunMode because of choices
        help="Running modes, see the choice option descriptions below. (default: s)",
    )
    parser.add_argument(
        "-n",
        "--nlocations",
        type=number_of_locations,
        default=10,
        metavar="INT|PERCENT|all",
        help=(
            "Number of locations in code to randomly select for mutation from possible targets, "
            "a percentage such as 25%%, or all. (default: 10)"
        ),
    )
    parser.add_argument(
        "--spread",
        action="store_true",
        help="Take the sample from every file in turn, so that none is left out.",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=str,
        metavar="PATH",
        help="File for the results: JSON if its name ends in .json, else RST. (default: no file)",
    )
    parser.add_argument(
        "-r",
        "--rseed",
        type=int,
        action=PositiveIntegerAction,
        metavar="INT",
        help="Random seed to use for sample selection.",
    )
    parser.add_argument(
        "-s",
        "--src",
        required=False,
        type=lambda x: Path(x),
        metavar="PATH",
        help=(
            "Source code (file or directory) for mutation testing. "
            "(default: auto-detection attempt)."
        ),
    )
    parser.add_argument(
        "-t",
        "--testcmds",
        required=False,
        default="pytest",
        metavar="STR_CMDS",
        # shelx.split will appropriately handle embedded quotes etc. for tokenization.
        type=lambda x: shlex.split(x),
        help="Test command string to execute. (default: 'pytest')",
    )
    parser.add_argument(
        "-y",
        "--only",
        type=str,
        action=ValidCategoryAction,
        nargs="*",
        default=[],
        metavar="STR",
        help="Only use these mutation categories for trials. (default: empty list)",
    )
    parser.add_argument(
        "-x",
        "--exception",
        type=int,
        action=PositiveIntegerAction,
        metavar="INT",
        help="Count of survivors to raise Mutation Exception for system exit.",
    )
    verbosity: argparse._MutuallyExclusiveGroup = parser.add_mutually_exclusive_group()
    verbosity.add_argument(
        "--debug", action="store_true", help="Turn on DEBUG level logging output."
    )
    verbosity.add_argument(
        "--quiet",
        action="store_true",
        help="Print only errors, and neither the test command nor the output of the tests.",
    )
    parser.add_argument(
        "--nocov", action="store_true", help="Ignore coverage files for optimization."
    )
    parser.add_argument(
        "--select",
        action="store_true",
        help="Run only the tests that reach the mutated line, according to the coverage file.",
    )
    parser.add_argument(
        "--all-failures",
        action="store_true",
        help="Run all tests for every mutant, and count the mutants that each test detects. "
        "Only with pytest.",
    )
    parser.add_argument(
        "--recheck",
        action="store_true",
        help="Run the test that detected a mutant again without it, and report FLAKY if it fails "
        "there too. Only with pytest.",
    )
    parser.add_argument(
        "--resume",
        action="store_true",
        help=f"Go on with a run that was stopped, with the results in {resume.RESULTS_FILE}.",
    )
    parser.add_argument(
        "--parallel",
        action="store_true",
        help="Run trials at the same time, one for each available processor.",
    )
    parser.add_argument(
        "-j",
        "--jobs",
        type=int,
        action=PositiveIntegerAction,
        default=None,
        metavar="INT",
        help=(
            "Number of trials to run at the same time. 1 runs them one by one. "
            "(default: 1, or the number of processors with --parallel)"
        ),
    )
    parser.add_argument(
        "--no-color",
        action="store_true",
        help="Print no color codes. There are none anyway if the output is not a terminal.",
    )
    parser.add_argument(
        "--cleanenv",
        action="store_true",
        help="Hide environment variables from the tests, except for basic ones such as PATH.",
    )
    parser.add_argument(
        "--keepenv",
        action="append",
        default=[],
        metavar="NAME",
        help="Environment variable to keep with --cleanenv, multiple entries supported.",
    )
    parser.add_argument(
        "--timeout_factor",
        help="If a mutation trial running time is beyond this factor multiplied by the "
        "clean trial running time then that mutation trial is aborted and "
        "logged as a timeout.",
        default=5,
        type=float,
        metavar="FLOAT > 1",
        action=get_constrained_float_action(min_val=1, max_val=None),
    )

    return parser


def cli_epilog() -> str:
    """Epilog for the help output."""
    main_epilog: str = dedent(
        """
    Additional command argument information:
    ========================================

    Skip/Only Category Lists:
    -------------------------
     - Use -k and -y to set skip/only lists of mutation categories. If -y categories are set then
       all mutation categories except those specified are skipped during trials. If -k categories
       are set then all mutations categories except those specified are considered. If you set both
       -k and -y then the only categories are selected first, and then the skipped
       categories are removed from the candidate set.

    Exclude:
    --------
     - Useful for excluding files and folders that are not included in test coverage. You can set
       the arg multiple times for additional files e.g. mutatest2 -e src/__init__.py
       -e src/_devtools.py would exclude both src/__init__.py and src/_devtools.py from mutation
       processing.

    Mode:
    ------
     - f: full mode, run all possible combinations (slowest but most thorough).
     - s: break on first SURVIVOR per mutated location e.g. if there is a single surviving mutation
          at a location move to the next location without further testing.
          This is the default mode.
     - d: break on the first DETECTION per mutated location e.g. if there is a detected mutation on
          at a location move to the next one.
     - sd: break on the first SURVIVOR or DETECTION (fastest, and least thorough).

     The API for mutatest2.run.run_mutation_trials offers finer control over the
     run method beyond the CLI.

    Output:
    -------
     - You can specify a file name or a full path. The folders in the path will be created if they
       do not already exist. The output is a text file formatted in RST headings.

    Src:
    ----
     - This can be a file or a directory. If it is a directory it is recursively searched for .py
       files. Note that the __pycache__ file associated with the file (or sub-files in a directory)
       will be manipulated during mutation testing. If this argument is unspecified, mutatest2 will
       look for Python packages in the current folder, and use the first one in alphabetical
       order.

    Testcmds:
    ---------
     - Specify custom test commands as a string e.g. 'pytest -m "not slow"' for running only
       the test suite without the marked "slow" tests. Shlex.split() is used to parse the
       entered command string. Mutant status e.g. SURVIVED vs. DETECTED is based on the
       return code of the command. Return code 0 = SURVIVED, 1, 2 or a crash = DETECTED, 4
       and 5 = ERROR, and all others are UNKNOWN. Stdout is shown from the command if --debug
       mode is enabled.

    Exception:
    ----------
     - A count of survivors for raising an exception after the trials. This is useful if you want
       to raise a system-exit error in automatic running of the trials. For example, you could
       have a continuous integration pipeline stage that runs mutatest2 over an important section
       of tests (optionally specifying a random seed or categories) and cause a system exit if
       a set number of allowable survivors is exceeded.

    Select:
    -------
     - Run only the tests that reach the mutated line, and stop at the first failure. This needs
       pytest, and a coverage file that says which test ran which line. Create it first with
       'pytest --cov=PACKAGE --cov-context=test'. If it is not certain which tests reach a line,
       all of them run.

    Parallel:
    ---------
     - Run trials at the same time, one for each processor that is available to mutatest2. Use
       --jobs N to run N trials at the same time instead, with or without --parallel.
       A buffer of 10s is added to the calculated timeout (based on the clean trial run time and
       timeout_factor argument) to avoid false timeouts with dispatch scheduling on fast test
       trials in subprocess execution. Parallel pycache is managed by setting the environment
       variable PYTHONPYCACHEPREFIX to a subdirectory in '.mutatest2_cache/' for each trial.
       These cache files, and the '.mutatest2_cache/' directory, are removed after running.

    Cleanenv:
    ---------
     - Mutants are broken on purpose, and they run with your permissions. With --cleanenv, the test
       commands don't see your environment variables, which may hold passwords or tokens. Basic
       variables such as PATH and HOME are kept. Use --keepenv NAME for each other variable that
       your tests need. This doesn't protect your files or your network. Use a container for that.
    """
    )

    header: str = "Supported mutation sets"
    description: str = (
        "These are the current operations that are mutated as compatible sets. "
        "Use the category code for only/skip selections."
    )
    mutation_epilog: list[str] = [header, "=" * len(header), description, "\n"]
    mutop: MutationOpSet
    for mutop in transformers.get_compatible_operation_sets():
        mutation_epilog.extend(
            [
                mutop.name,
                "-" * len(mutop.name),
                f" - Description: {mutop.desc}",
                f" - Members: {'  '.join(sorted(map(transformers.as_code, mutop.operations)))}",
                f" - Category Code: {mutop.category!s}\n",
            ]
        )

    meta_info: str = dedent(
        """
    mutatest2 information
    =====================
     - Version: {version}
     - License: {license}
     - URL: {url}
     - {copyright}
    """
    ).format_map(
        {
            "version": importlib.metadata.version("mutatest2"),
            "license": mutatest2.__license__,
            "url": HOMEPAGE,
            "copyright": mutatest2.__copyright__,
        }
    )

    return "\n".join([main_epilog] + mutation_epilog + [meta_info])


####################################################################################################
# INI FILE CONFIGURATION AND OVERRIDES FROM CLI
####################################################################################################


def get_parser_actions(parser: argparse.ArgumentParser) -> ParserActionMap:
    """Create a parser action map.

    It is used to mix the command list from the CLI and the ini config file.

    ParserActionMap has both actions and types e.g.,

    .. code-block:: python

        # action-types:

        {argparse._HelpAction: ['help'],
         mutatest2.cli.ValidCategoryAction: ['skip', 'only'],
         argparse._AppendAction: ['exclude'],
         argparse._StoreAction: ['mode', 'output', 'src', 'testcmds'],
         mutatest2.cli.PositiveIntegerAction: ['nlocations', 'rseed', 'exception'],
         argparse._StoreTrueAction: ['debug', 'nocov']}

        # actions:

        {'-h': '--help',
         '-k': '--skip',
         '-e': '--exclude',
         '-m': '--mode',
         '-n': '--nlocations',
         '-o': '--output',
         '-r': '--rseed',
         '-s': '--src',
         '-t': '--testcmds',
         '-x': '--exception',
         '-y': '--only',
         '--debug': '--debug',
         '--parallel': '--parallel',
         '--nocov': '--nocov'}

    Args:
        parser: the argparser

    Returns:
        ParserActionMap: includes actions and action_types
    """
    actions: dict[str, str] = {}
    action_types: dict[Any, list[str]] = {}

    action: argparse.Action
    for action in parser._actions:
        # build the actions
        # option_strings is either [-r, --rseed] or [--debug] for short-hand options
        actions[action.option_strings[0]] = action.option_strings[-1]

        # build the action_types
        # values align to the keywords that can be used in the INI config
        try:
            action_types[type(action)].append(action.option_strings[-1].removeprefix("--"))

        except KeyError:
            action_types[type(action)] = [action.option_strings[-1].removeprefix("--")]

    return ParserActionMap(actions=actions, action_types=action_types)


def read_ini_config(
    config_path: Path, sections: list[str] | None = None
) -> configparser.SectionProxy:
    """Read a config_path using ConfigParser.

    Args:
        config_path: path to the INI config file
        sections: sections of config file to return, default to ['mutatest2'] if None

    Returns:
        config section proxy

    Raises:
        KeyError: if none of the ``sections`` is in ``config_path``.
    """
    sections = sections or ["mutatest2"]
    config: configparser.ConfigParser = configparser.ConfigParser()
    # ensures [  mutatest2  ] is valid like [mutatest2] in a section key
    config.SECTCRE = re.compile(r"\[ *(?P<header>[^]]+?) *\]")

    config.read(config_path)

    # Attempt sections in the list, if none are matched raise a KeyError
    section: str
    for section in sections:
        try:
            return config[section]
        except KeyError:
            continue

    raise KeyError


def parse_ini_config_with_cli(
    parser: argparse.ArgumentParser, ini_config: configparser.SectionProxy, cli_args: Sequence[str]
) -> list[str]:
    """Combine the INI file settings with the CLI args, using the CLI args as the override.

    Args:
        parser: the argparser
        ini_config: the section of the parsed INI file
        cli_args: the original cli args

    Returns:
        Updated args mixing INI and CLI, with CLI used as the override
    """
    action_maps: ParserActionMap = get_parser_actions(parser)
    final_args_list: list[str] = [action_maps.actions.get(i, i) for i in cli_args]

    def ws_proc(value: str) -> list[str]:
        """Split a configparser section value on spaces and newlines."""
        return value.replace("\n", " ").split()

    k: str
    for k in ini_config:
        arg_key: str = f"--{k}"

        if arg_key in action_maps.actions.values() and arg_key not in final_args_list:
            if k in action_maps.action_types[ValidCategoryAction]:
                values: list[str] = ws_proc(ini_config[k])
                final_args_list.extend([arg_key] + values)

            elif k in action_maps.action_types[argparse._StoreTrueAction]:
                if ini_config.getboolean(k):
                    final_args_list.append(arg_key)

            elif k in action_maps.action_types[argparse._AppendAction]:
                values = ws_proc(ini_config[k])
                final_args_list.extend(
                    [i for j in list(itertools.product([arg_key], values)) for i in j]
                )

            else:
                final_args_list.extend([arg_key, ini_config[k]])

    return final_args_list


####################################################################################################
# SETTINGS IN PYPROJECT.TOML
####################################################################################################


def given_options(parser: argparse.ArgumentParser, args: Sequence[str]) -> dict[str, Any]:
    """Parse arguments, and leave out the options that are not among them.

    Args:
        parser: the parser, which loses its default values
        args: the arguments

    Returns:
        The values of the options that are in the arguments, by the long names of the options
    """
    # No option can be given the value None, so None marks those that are not there.
    parser.set_defaults(**dict.fromkeys(vars(parser.parse_args([]))))
    values: dict[str, Any] = vars(parser.parse_args(args))
    return {name: value for name, value in values.items() if value is not None}


def setting_as_args(name: str, value: Any, default: Any) -> list[str]:
    """Write a setting as command line arguments, so that the parser can check it.

    Args:
        name: the name of the setting, which is the long name of an option
        value: the value from the file
        default: the default value of the option, which shows whether it is a list or a flag

    Returns:
        The arguments

    Raises:
        TypeError: if the option needs another type of value.
    """
    if isinstance(default, bool):
        if not isinstance(value, bool):
            raise TypeError(f"{name} must be true or false")
        return [f"--{name}"] if value else []

    if isinstance(default, list):
        if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
            raise TypeError(f"{name} must be a list of strings")
        # These two take all their values at once. The others are repeated for each value.
        if name in {"only", "skip"}:
            return [f"--{name}", *value]
        return [f"--{name}={item}" for item in value]

    if isinstance(value, bool) or not isinstance(value, str | int | float):
        raise TypeError(f"{name} must be a string or a number")
    return [f"--{name}={value}"]


def read_pyproject(path: Path = PYPROJECT_FILE) -> dict[str, Any] | None:
    """Read and check the settings in the ``[tool.mutatest2]`` table of a TOML file.

    If something is wrong with them, this stops the program with a message that names the file.

    Args:
        path: the file

    Returns:
        The values of the options that are set, or None if there is no such file or table
    """
    if not path.exists():
        return None

    parser: argparse.ArgumentParser = cli_parser()
    parser.prog = str(path)
    parser.usage = f"see {HOMEPAGE}usage/#save-the-settings"

    args: list[str] = []
    try:
        settings: dict[str, Any] | None = (
            tomllib.loads(path.read_text(encoding="utf-8")).get("tool", {}).get("mutatest2")
        )
        if settings is None:
            return None

        names: set[str] = set(vars(parser.parse_args([])))
        name: str
        value: Any
        for name, value in settings.items():
            if name not in names:
                raise ValueError(f"there is no setting called {name}")
            args.extend(setting_as_args(name, value, parser.get_default(name)))
    except (TypeError, ValueError) as error:  # Invalid TOML is a ValueError too.
        parser.error(str(error))

    return given_options(parser, args)


####################################################################################################
# CLI REPORTING OUTPUTS
####################################################################################################


def cli_summary_report(
    src_loc: Path,
    args: argparse.Namespace,
    locs_mutated: int,
    locs_identified: int,
    runtimes: TrialTimes,
    locs_marked: int = 0,
) -> str:
    """Create a command line summary header for the final reporting.

    Args:
        src_loc: source location
        args: argparse namespace from cli
        locs_mutated: total locations that were mutated
        locs_identified: total locations identified as potential mutations
        runtimes: trial times for the clean trials and mutation trials
        locs_marked: total locations that were skipped because of a comment

    Returns:
        str
    """
    cli_summary_template: str = dedent(
        """\
    mutatest2 diagnostic summary
    ============================
     - Source location: {src_loc}
     - Test commands: {testcmds}
     - Mode: {mode}
     - Excluded files: {exclude}
     - N locations input: {n_locs}
     - Random seed: {seed}

    Random sample details
    ---------------------
     - Total locations mutated: {locs_mutated}
     - Total locations identified: {locs_identified}
     - Location sample coverage: {coverage} %
     - Locations skipped because of a comment: {locs_marked}


    Running time details
    --------------------
     - Clean trial run time: {ct1}
     - Mutation trials total run time: {mt}
    """
    )

    coverage: float = 0.0

    if locs_identified > 0:
        coverage = (locs_mutated / locs_identified) * 100

    fmt_map: dict[str, Any] = {
        "src_loc": str(src_loc.resolve()),
        "testcmds": args.testcmds,
        "mode": args.mode,
        "exclude": args.exclude,
        "n_locs": args.nlocations,
        "seed": args.rseed,
        "locs_mutated": locs_mutated,
        "locs_identified": locs_identified,
        "coverage": f"{coverage:.2f}",
        "locs_marked": locs_marked,
        "ct1": runtimes.clean_trial_1,
        "mt": runtimes.mutation_trials,
    }

    return cli_summary_template.format_map(fmt_map)


####################################################################################################
# CLI ACTIONS - LOCATIONS, EXCEPTIONS, FILTERING SELECTIONS
####################################################################################################


def find_packages(folder: Path = Path(".")) -> list[str]:
    """List the names of the top-level packages in a folder.

    Args:
        folder: the folder to look in, defaults to the current one

    Returns:
        Sorted names of the subfolders that hold an ``__init__.py``. Folders of tests come last.
    """
    names: list[str] = [
        p.parent.name for p in folder.glob("*/__init__.py") if p.parent.name.isidentifier()
    ]
    return sorted(names, key=lambda name: (name in {"test", "tests"}, name))


def get_src_location(src_loc: Path | None = None) -> Path:
    """Check that the source location exists, or find a package if it is not set.

    Args:
        src_loc: current source location, defaults to None

    Returns:
        Path to the source location

    Raises:
        FileNotFoundError: if the source location doesn't exist.
    """
    if not src_loc:
        find_pkgs: list[str] = find_packages()
        if find_pkgs:
            src_loc = Path(find_pkgs[0])
            return src_loc
    else:
        if src_loc.exists():
            return src_loc

    raise FileNotFoundError(
        "No source directory specified or automatically detected. "
        "Use --src or --help to see options."
    )


def selected_categories(only: list[str], skip: list[str]) -> list[str]:
    """Create the selected categories from the skip/only set to use in filtering.

    Args:
        only: list of categories
        skip: list of categories

    Returns:
        Selection set of mutation categories
    """
    all_mutations: set[str] = {m.category for m in transformers.get_compatible_operation_sets()}
    w_set: set[str] = set(only)
    b_set: set[str] = set(skip)

    if w_set:
        return list(w_set - b_set)

    return list(all_mutations - b_set)


def clean_environment(environment: Mapping[str, str], keep: Iterable[str]) -> dict[str, str]:
    """Leave out the environment variables that the tests are not known to need.

    Args:
        environment: the environment variables
        keep: names of variables to keep in addition to ``SAFE_VARIABLES``

    Returns:
        The variables to keep, with their values
    """
    names: frozenset[str] = SAFE_VARIABLES.union(keep)
    return {k: v for k, v in environment.items() if k in names or k.startswith("LC_")}


def exception_processing(n_survivors: int, trial_results: list[MutantTrialResult]) -> None:
    """Raise a custom mutation exception if ``n_survivors`` count is met.

    Args:
        n_survivors: tolerance number for survivors
        trial_results: results from the trials

    Returns:
        None

    Raises:
        SurvivingMutantException: if the number of survivors is exceeded.
    """
    survived: ReportedMutants = report.get_reported_results(trial_results, "SURVIVED")
    if len(survived.mutants) >= n_survivors:
        message: str = run.colorize_output(
            f"Survivor tolerance breached: {len(survived.mutants)} / {n_survivors}", "red"
        )
        raise SurvivingMutantException(message)

    LOGGER.info(
        "%s",
        run.colorize_output(
            f"Survivor tolerance OK: {len(survived.mutants)} / {n_survivors}", "green"
        ),
    )


####################################################################################################
# MAIN COMMAND LINE ROUTINE
####################################################################################################


def cli_args(args: Sequence[str], search_config_files: bool = True) -> argparse.Namespace:
    """Command line arguments as parsed args.

    Settings in ``pyproject.toml`` replace the default values, and the arguments replace both. The
    files in ``SETTINGS_FILES`` are only used if ``pyproject.toml`` has no settings.

    Args:
        args: the argument sequence from the command line
        search_config_files: flag for looking for settings in files

    Returns:
        Parsed args from ArgumentParser. The extra attribute ``set_in_file`` maps the options that
        come from a configuration file to the path of that file.
    """
    parser: argparse.ArgumentParser = cli_parser()
    parser.set_defaults(set_in_file={})

    if search_config_files:
        given: dict[str, Any] = given_options(cli_parser(), args)
        settings: dict[str, Any] | None = read_pyproject()
        if settings is not None:
            if "debug" in given or "quiet" in given:
                # These exclude each other, so either one replaces both of them in the file.
                given = {"debug": False, "quiet": False} | given
            from_file: dict[str, Any] = {k: v for k, v in settings.items() if k not in given}
            return argparse.Namespace(
                **vars(parser.parse_args([]))
                | from_file
                | given
                | {"set_in_file": dict.fromkeys(from_file, PYPROJECT_FILE.resolve())}
            )

        ini_config_file: SettingsFile
        for ini_config_file in SETTINGS_FILES:
            if ini_config_file.path.exists():
                try:
                    ini_config: configparser.SectionProxy = read_ini_config(
                        ini_config_file.path, ini_config_file.sections
                    )
                    name: str
                    for name in given:
                        ini_config.pop(name, None)
                    ini_cli_args: list[str] = parse_ini_config_with_cli(parser, ini_config, args)
                    parsed_args: argparse.Namespace = parser.parse_args(ini_cli_args)
                    # The settings from the file come after the original arguments.
                    parsed_args.set_in_file = {
                        arg.removeprefix("--"): ini_config_file.path.resolve()
                        for arg in ini_cli_args[len(args) :]
                        if arg.startswith("--")
                    }
                    return parsed_args

                except KeyError:
                    # read_ini_config will raise KeyError if the section is not valid
                    continue

    return parser.parse_args(args)


def log_commands_and_output(args: argparse.Namespace) -> None:
    """Show the test command and the output file, and whether they come from a configuration file.

    Also warn about settings in one of the older configuration files.

    A configuration file that somebody else wrote can run any command and overwrite any file.
    Show this before it happens.

    Args:
        args: argparse arguments

    Returns:
        None, logs the settings
    """
    shown: dict[str, tuple[str, str]] = {"testcmds": ("Test command", shlex.join(args.testcmds))}
    if args.output:
        shown["output"] = ("Report file", str(Path(args.output).resolve()))

    option: str
    name: str
    value: str
    for option, (name, value) in shown.items():
        file: Any = args.set_in_file.get(option)
        LOGGER.info("%s: %s%s", name, value, f" (set in {file})" if file else "")

    old_file: Any
    for old_file in set(args.set_in_file.values()) - {PYPROJECT_FILE.resolve()}:
        LOGGER.info(
            "%s",
            run.colorize_output(
                f"Move the settings in {old_file} to the [tool.mutatest2] table of pyproject.toml. "
                f"mutatest2 6 will no longer read them. See {HOMEPAGE}usage/#save-the-settings",
                "yellow",
            ),
        )


def cli_main() -> None:
    """Entry point to run CLI args and execute main function."""
    # Run a quick check at the beginning in case of later OS errors.
    cache.check_cache_invalidation_mode()
    args: argparse.Namespace = cli_args(sys.argv[1:])
    previous_handlers: dict[int, Any] = run.exit_on_signals()
    try:
        main(args)
    except run.BaselineTestException as error:
        # The output of the tests is already on the screen, so a traceback would only hide it.
        sys.exit(f"\n{error}")
    finally:
        number: int
        handler: Any
        for number, handler in previous_handlers.items():
            signal.signal(number, handler)


def stop_at_first_failure(
    run_tests: Callable[[], timedelta], more_options: str = "", stop: bool = True
) -> timedelta:
    """Make pytest stop at the first failure from now on, and leave its cache folder alone.

    One failure is enough to detect a mutant. The options go into the environment of this process,
    which every test command inherits. Other test commands than pytest ignore them. A plugin ends
    pytest after a failure, even if the failed test has left a thread behind.

    Args:
        run_tests: runs the unchanged tests, to check that they pass with the options
        more_options: other options for pytest to add
        stop: whether to stop at the first failure. False for ``--all-failures``.

    Returns:
        The time that the tests took

    Raises:
        BaselineTestException: if the tests don't pass without the options either.
    """
    before: str = os.environ.get(PYTEST_OPTIONS, "")
    path_before: str | None = os.environ.get("PYTHONPATH")
    first_failure: str = "-x " if stop else ""
    options: str = f"{first_failure}-p no:cacheprovider {more_options}".strip()
    with_plugin: str = f"{options} -p {EXIT_PLUGIN}"
    os.environ[PYTEST_OPTIONS] = f"{before} {with_plugin}".strip()
    os.environ["PYTHONPATH"] = os.pathsep.join(filter(None, [path_before, str(PLUGIN_FOLDER)]))
    tests: selection.RecordedTests
    with selection.record_tests(os.environ) as tests:
        try:
            return run_tests()
        except run.BaselineTestException:
            LOGGER.info("The tests fail. Running them once more.")
    try:
        seconds: timedelta = run_tests()
    except run.BaselineTestException:
        # A test command with "python -E" for example doesn't find the plugin.
        if path_before is None:
            del os.environ["PYTHONPATH"]
        else:
            os.environ["PYTHONPATH"] = path_before
        LOGGER.info(
            "The tests fail when pytest gets the options %s. Running them again with %s.",
            with_plugin,
            options,
        )
    else:
        warn_of_flaky_tests(tests.failed)
        return seconds
    os.environ[PYTEST_OPTIONS] = f"{before} {options}".strip()
    try:
        return run_tests()
    except run.BaselineTestException:
        # Some tests need the cache of pytest, or start pytest themselves and expect failures.
        os.environ[PYTEST_OPTIONS] = before
        LOGGER.info(
            "The tests fail when pytest gets the options %s. "
            "Running them again without these options.",
            options,
        )
    try:
        return run_tests()
    except run.BaselineTestException:
        # The message of the exception can't name them, and --quiet hides the output.
        if tests.failed:
            LOGGER.error("Failed in the first run:\n%s", "\n".join(tests.failed))
        raise


def warn_of_flaky_tests(failed: list[str]) -> None:
    """Say which tests failed once and then passed, and how to leave them out.

    Args:
        failed: the names of the tests that failed the first time, if they are known

    Returns:
        None
    """
    if not failed:
        LOGGER.warning(
            "The tests failed and then passed when run again, so one of them may be flaky. "
            "A flaky test can make a mutant look detected."
        )
        return
    LOGGER.warning(
        "These tests failed and then passed when run again, so they may be flaky:\n%s\n"
        "A flaky test can make a mutant look detected. To leave them out, add this to the pytest "
        "command in --testcmds: %s",
        "\n".join(failed),
        " ".join(f"--deselect {shlex.quote(name)}" for name in failed),
    )


def saved_results(args: argparse.Namespace, src_loc: Path) -> resume.SavedResults:
    """Find the results that a stopped run has left, and get ready to save those of this run.

    Without a random seed, this sets one in the arguments, so that the report names it.

    Args:
        args: argparse arguments
        src_loc: the source location

    Returns:
        The saved results
    """
    # What the result of a trial depends on, besides the code. Which trials run doesn't matter.
    options: dict[str, object] = {
        "mutatest2": importlib.metadata.version("mutatest2"),
        "python": sys.version,
        "source": str(src_loc.resolve()),
        "testcmds": args.testcmds,
        "timeout_factor": args.timeout_factor,
        "pytest": os.environ.get(PYTEST_OPTIONS, ""),
        "select": args.select,
        "all_failures": args.all_failures,
        "recheck": args.recheck,
    }
    mark: str = resume.fingerprint([Path.cwd(), src_loc], options)
    saved: resume.SavedResults = resume.SavedResults(mark, args.rseed, args.resume)
    args.rseed = saved.seed
    return saved


def first_test_runs(
    args: argparse.Namespace, src_loc: Path, run_tests: Callable[[], timedelta]
) -> timedelta:
    """Run the unchanged tests, and record which test runs which line if ``--select`` needs it.

    Args:
        args: argparse arguments
        src_loc: the source location
        run_tests: runs the unchanged tests once

    Returns:
        The time that the tests took

    Raises:
        BaselineTestException: if the tests don't pass.
    """
    more_options: str = f"-p {pytest_plugin.__name__}" if args.select else ""
    stop: bool = not args.all_failures

    def recorded() -> timedelta:
        """Run the tests with coverage, by test."""
        with selection.record_coverage(src_loc):
            return run_tests()

    if args.select and not selection.can_record_coverage():
        LOGGER.warning(
            "Without pytest-cov, mutatest2 can't record which test runs which line. "
            "--select then needs a coverage file from `pytest --cov --cov-context=test`."
        )
    elif args.select:
        try:
            return stop_at_first_failure(recorded, more_options, stop)
        except run.BaselineTestException:
            # The tests may run in another environment, which doesn't have pytest-cov.
            LOGGER.warning("The tests fail while their coverage is recorded. Trying without.")
    return stop_at_first_failure(run_tests, more_options, stop)


def main(args: argparse.Namespace) -> None:
    """Main CLI function to run the mutation trials and report results.

    Args:
        args: argparse arguments

    Returns:
        None, reports output
    """
    if args.all_failures and args.select:
        sys.exit("--all-failures runs all tests, so it can't be used with --select.")
    src_loc: Path = get_src_location(args.src)

    # set the logging level based on the debug and quiet flags in args
    # when in debug mode the test stdout is not captured by subprocess.run
    logging.basicConfig(
        format=DEBUG_FORMAT if args.debug else FORMAT,
        level=logging.DEBUG if args.debug else logging.WARNING if args.quiet else logging.INFO,
        stream=sys.stdout,
    )

    run.COLOR.set(not args.no_color)
    log_commands_and_output(args)
    if args.cleanenv:
        # Every test command inherits the environment of this process.
        kept: dict[str, str] = clean_environment(os.environ, args.keepenv)
        LOGGER.info("Hiding %s environment variables from the tests.", len(os.environ) - len(kept))
        os.environ.clear()
        os.environ.update(kept)

    # Before the tests run, which may write files.
    saved: resume.SavedResults = saved_results(args, src_loc)
    percentage: float | None = percentage_of_locations(args.nlocations)
    # The number of jobs decides, if there is one.
    parallel: bool = bool(args.parallel if args.jobs is None else args.jobs > 1)
    warm_cache: Path | None = None
    if parallel:
        warm_cache = run.PARALLEL_PYCACHE_DIR / uuid.uuid4().hex
    try:
        test_times: dict[str, float] = {}
        with selection.record_times(test_times) if args.select else contextlib.nullcontext():
            clean_runtime: timedelta = first_test_runs(
                args,
                src_loc,
                lambda: run.first_test_run(
                    src_loc=src_loc,
                    test_cmds=args.testcmds,
                    show_output=not args.quiet,
                    # A percentage usually gives more locations than there are processors.
                    n_locations=args.nlocations if percentage is None else sys.maxsize,
                    warm_cache=warm_cache,
                    workers=args.jobs,
                ),
            )

        # Run the mutation trials based on the input argument
        # set categories if present
        filter_codes: list[str] = []
        if len(args.only) > 0 or len(args.skip) > 0:
            filter_codes = selected_categories(only=args.only, skip=args.skip)

        # Build the running configuration for the mutation trials
        run_mode: RunMode = RunMode(args.mode)

        config: Config = Config(
            n_locations=args.nlocations if percentage is None else 0,
            percentage=percentage,
            spread=args.spread,
            exclude_files=args.exclude,
            filter_codes=filter_codes,
            random_seed=saved.seed,
            reuse_trials=saved.keep,
            break_on_detected=run_mode.break_on_detection,
            break_on_survival=run_mode.break_on_survival,
            break_on_error=run_mode.break_on_error,
            break_on_unknown=run_mode.break_on_unknown,
            break_on_timeout=run_mode.break_on_timeout,
            all_replacements=args.mode == "f",
            ignore_coverage=args.nocov,
            max_runtime=args.timeout_factor * clean_runtime.total_seconds(),
            multi_processing=parallel,
            workers=args.jobs,
            warm_cache=warm_cache,
            select_tests=args.select,
            recheck=args.recheck,
            clean_runtime=clean_runtime.total_seconds(),
            test_times=test_times,
            show_progress=not args.quiet,
            show_output=not args.quiet,
        )

        run.check_mutants_are_loaded(src_loc=src_loc, test_cmds=args.testcmds, config=config)

        with run.keep_coverage_file():
            results_summary: ResultsSummary = run.run_mutation_trials(
                src_loc=src_loc, test_cmds=args.testcmds, config=config
            )
    finally:
        if warm_cache:
            shutil.rmtree(warm_cache, ignore_errors=True)
            run.remove_parallel_cache_folder()

    try:
        report_results(
            src_loc,
            args,
            results_summary,
            TrialTimes(
                clean_trial_1=clean_runtime,
                clean_trial_2=None,
                mutation_trials=results_summary.total_runtime,
            ),
        )

        if args.exception:
            LOGGER.info("Survivor tolerance check for %s surviving mutants.", args.exception)
            exception_processing(args.exception, results_summary.results)
    except SurvivingMutantException:
        saved.remove()  # The run is complete.
        raise
    saved.remove()


def report_results(
    src_loc: Path, args: argparse.Namespace, results_summary: ResultsSummary, runtimes: TrialTimes
) -> None:
    """Show the results, and write them to a file if the user asked for one.

    Args:
        src_loc: the source location
        args: argparse arguments
        results_summary: the results of the trials
        runtimes: the times of the clean trials and the mutation trials

    Returns:
        None, reports output
    """
    # create the report of results
    cli_report: str = cli_summary_report(
        src_loc=src_loc,
        args=args,
        locs_mutated=results_summary.n_locs_mutated,
        locs_identified=results_summary.n_locs_identified,
        runtimes=runtimes,
        locs_marked=results_summary.n_locs_marked,
    )

    trial_report: str
    display_results: DisplayResults
    trial_report, display_results = report.analyze_mutant_trials(
        results_summary.results, count_tests=args.all_failures
    )
    if args.all_failures and not any(trial.ran_tests for trial in results_summary.results):
        LOGGER.warning("The names of the tests are not known, which needs pytest as test command.")

    LOGGER.info("CLI Report:\n\n%s", cli_report)
    LOGGER.info("Trial Summary Report:\n\n%s\n", display_results.summary)
    LOGGER.info("Detected mutations:%s\n", display_results.detected)
    LOGGER.info("Timedout mutations:%s\n", display_results.timedout)
    LOGGER.info("Surviving mutations:%s\n", display_results.survived)
    if display_results.flaky:
        LOGGER.info("Flaky detections:%s\n", display_results.flaky)
    if display_results.tests:
        LOGGER.info("%s\n", display_results.tests)

    if args.output:
        output: Path = Path(args.output)
        text: str = f"{cli_report}\n{trial_report}"
        if output.suffix.lower() == ".json":
            details: dict[str, Any] = {
                "version": importlib.metadata.version("mutatest2"),
                "datetime": datetime.now(tz=UTC).isoformat(),
                "source": str(src_loc.resolve()),
                "testcmds": args.testcmds,
                "mode": args.mode,
                "excluded": [str(path) for path in args.exclude],
                "nlocations": args.nlocations,
                "seed": args.rseed,
            }
            text = report.json_report(results_summary, details, count_tests=args.all_failures)
        report.write_report(text, output)
