# This file is used to manage the dependencies. It is
# used by gclient to determine what version of each dependency to check out, and
# where.
#
# For more information, please refer to the official documentation:
#   https://sites.google.com/a/chromium.org/dev/developers/how-tos/get-the-code
#
# When adding a new dependency, please update the top-level .gitignore file
# to list the dependency's destination directory.
#
# -----------------------------------------------------------------------------
# Rolling deps
# -----------------------------------------------------------------------------
# All repositories in this file are git-based, using Chromium git mirrors where
# necessary (e.g., a git mirror is used when the source project is SVN-based).
# To update the revision that Chromium pulls for a given dependency:
#
#  # Create and switch to a new branch
#  git new-branch depsroll
#  # Run roll-dep (provided by depot_tools) giving the dep's path and optionally
#  # a regex that will match the line in this file that contains the current
#  # revision. The script ALWAYS rolls the dependency to the latest revision
#  # in origin/master. The path for the dep should start with src/.
#  roll-dep src/third_party/foo_package/src foo_package.git
#  # You should now have a modified DEPS file; commit and upload as normal
#  git commit -aspv_he
#  git cl upload
#
# For more on the syntax and semantics of this file, see:
#   https://bit.ly/chromium-gclient-conditionals
#
# which is a bit incomplete but the best documentation we have at the
# moment.

# We expect all git dependencies specified in this file to be in sync with git
# submodules (gitlinks).
git_dependencies = 'SYNC'

use_relative_paths = True

vars = {
  'buildtools_git': 'https://chromium.googlesource.com/chromium/src/buildtools.git',
  'clang_format_git': 'https://chromium.googlesource.com/external/github.com/llvm/llvm-project/clang/tools/clang-format.git',
  'crossbench_git': 'https://chromium.googlesource.com/crossbench',
  'web_tests_internal_git': 'https://chrome-internal.googlesource.com/chrome/web-tests-internal.git',
  # This variable is overridden in Chromium's DEPS file.
  'build_with_chromium': False,

  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling buildtools
  # and whatever else without interference from each other.
  'buildtools_revision': '1ca6a1cbdd1d2f3b47469756602e03a089fcff8d',
  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling clang-format
  # and whatever else without interference from each other.
  'clang_format_revision': '65b9a76faeba5f10c1f331ad729b3bae89defbbb',
  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling crossbench
  # and whatever else without interference from each other.
  'crossbench_revision': '23a50e609ab2ceff7681af765df80cbc3cf83216',

  # Set to False to skip development-only dependencies
  'checkout_web_tests_dev': True,

  # Check out the variations (Finch) test seeds used by --variations-seed.
  'checkout_variations_seed': False,

  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling txtpbfmt
  # and whatever else without interference from each other.
  'txtpbfmt_version': 'c14cacc311d3414a9d8549b2cc894afbbe55a6e9',

  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling the variations test seed
  # and whatever else without interference from each other.
  'variations_seed_version': '434JdIE9rUJVUk7oJtgjpFyci6LTsnp1qz6yB3NPKQkC',

  # Fetch the Google-internal CUJs, metrics and tools into internal/
  # (requires chrome-internal access).
  'checkout_web_tests_internal': False,

  # Three lines of non-changing comments so that
  # the commit queue can handle CLs rolling web-tests-internal
  # and whatever else without interference from each other.
  'web_tests_internal_revision': '1132a3587b66e4b350e7318888d30a490461f80d',
}

# Only these hosts are allowed for dependencies in this DEPS file.
# If you need to add a new host, contact chrome infrastructure team.
allowed_hosts = [
  'chromium.googlesource.com',
  'chrome-internal.googlesource.com',
]

deps = {
  'buildtools': {
    'url': Var('buildtools_git') + '@' + Var('buildtools_revision'),
    'condition': 'checkout_web_tests_dev and not build_with_chromium',
  },
  'third_party/clang-format/script': {
    'url': Var('clang_format_git') + '@' + Var('clang_format_revision'),
    'condition': 'checkout_web_tests_dev and not build_with_chromium',
  },
  'third_party/crossbench': Var('crossbench_git') + '@' + Var('crossbench_revision'),
  'third_party/txtpbfmt': {
    'packages': [
      {
        'package': 'infra/3pp/tools/txtpbfmt/${{platform}}',
        'version': 'version:3@{txtpbfmt_version}',
      },
    ],
    'condition': 'host_os == "linux" and checkout_web_tests_dev and not build_with_chromium',
    'dep_type': 'cipd',
  },
  'third_party/variations_seed': {
    'packages': [
      {
        'package': 'chromium/chrome/test/data/variations/cipd',
        'version': Var('variations_seed_version'),
      },
    ],
    'condition': 'checkout_variations_seed',
    'dep_type': 'cipd',
  },
  'internal': {
    'url': Var('web_tests_internal_git') + '@' + Var('web_tests_internal_revision'),
    'condition': 'checkout_web_tests_internal',
  },
}

# Contains hooks necessary to run web-tests
pre_deps_hooks = [
  {
    'name': 'vpython3_common',
    'pattern': '.',
    'action': [ 'vpython3',
                '-vpython-tool', 'install',
    ],
  },
]

recursedeps = [
  # Required to get the clang-format binaries via buildtools/DEPS.
  'buildtools',
  'third_party/crossbench',
]
