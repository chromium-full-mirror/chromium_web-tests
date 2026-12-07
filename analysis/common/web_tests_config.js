// Copyright 2026 The Chromium Authors
// Use of this source code is governed by a BSD-style license that can be
// found in the LICENSE file.

const DEFAULT_INDEX_URL = new URL(
    '../../cuj/crossbench/web-tests-index.hjson',
    import.meta.url,
);

const IS_NODE =
  typeof process !== 'undefined' && Boolean(process.versions?.node);

let nodeFs = null;
let nodeFileURLToPath = null;
let nodeHjson = null;

if (IS_NODE) {
  const [fsMod, moduleMod, urlMod] = await Promise.all([
    import('node:fs'),
    import('node:module'),
    import('node:url'),
  ]);
  nodeFs = fsMod;
  nodeFileURLToPath = urlMod.fileURLToPath;
  const require = moduleMod.createRequire(import.meta.url);
  const hjsonPath = urlMod.fileURLToPath(
      new URL(
          '../../third_party/crossbench/third_party/hjson_js/lib/hjson.js',
          import.meta.url,
      ),
  );
  nodeHjson = require(hjsonPath);
}

/**
 * Parses HJSON text using the Node bundled hjson_js or browser Hjson global.
 * @param {string} text
 * @return {object}
 */
export function parseHjson(text) {
  if (nodeHjson) {
    return nodeHjson.parse(text);
  }
  if (typeof globalThis !== 'undefined' && globalThis.Hjson?.parse) {
    return globalThis.Hjson.parse(text);
  }
  throw new Error(
      'Hjson parser is unavailable. Load Hjson before reading web-tests configs.',
  );
}

/**
 * Splits a formatted test name into {test, variant}.
 * Supports "<test> (<variant>)" (from parser.js), "<test>" (default), and
 * runner full_name "<test>_<variant>" when knownTests is provided.
 * @param {string} testName
 * @param {Set<string>=} knownTests
 * @return {{test: string, variant: string}}
 */
export function parseTestAndVariant(testName, knownTests) {
  if (!testName || typeof testName !== 'string') {
    return {test: '', variant: 'default'};
  }
  const parenMatch = testName.match(/^(.+?) \(([^()]+)\)$/);
  if (parenMatch) {
    return {test: parenMatch[1], variant: parenMatch[2]};
  }
  if (knownTests && knownTests.has(testName)) {
    return {test: testName, variant: 'default'};
  }
  if (knownTests) {
    let bestMatch = null;
    for (const candidate of knownTests) {
      if (
        testName.startsWith(`${candidate}_`) &&
        (!bestMatch || candidate.length > bestMatch.length)
      ) {
        bestMatch = candidate;
      }
    }
    if (bestMatch) {
      return {
        test: bestMatch,
        variant: testName.slice(bestMatch.length + 1),
      };
    }
  }
  return {test: testName, variant: 'default'};
}

/**
 * Resolves effective important_metrics for a parsed config and variant.
 * Precedence: variant -> config.defaults -> index.defaults -> [].
 * Setting important_metrics: [] at a higher level explicitly clears defaults.
 * @param {object|null} config
 * @param {string} variant
 * @param {object|null=} indexDefaults
 * @return {string[]}
 */
export function resolveImportantMetrics(config, variant, indexDefaults = null) {
  if (!config) {
    return [];
  }
  const variantConfig = config.variants?.[variant];
  if (Array.isArray(variantConfig?.important_metrics)) {
    return [...variantConfig.important_metrics];
  }
  if (Array.isArray(config?.defaults?.important_metrics)) {
    return [...config.defaults.important_metrics];
  }
  if (Array.isArray(indexDefaults?.important_metrics)) {
    return [...indexDefaults.important_metrics];
  }
  return [];
}

/**
 * Creates a cached loader for web-tests-index.hjson and per-test configs.
 * @param {{
 *   indexUrl?: URL,
 *   readTextSync?: (url: URL) => string,
 *   readTextAsync?: (url: URL) => Promise<string>,
 *   parse?: (text: string) => object,
 * }=} options
 * @return {object}
 */
export function createConfigLoader(options = {}) {
  const indexUrl = options.indexUrl || DEFAULT_INDEX_URL;
  const parse = options.parse || parseHjson;
  const readTextSync = options.readTextSync || null;
  const readTextAsync = options.readTextAsync || null;

  let indexData = null;
  let entriesMap = null;
  const configCache = new Map();

  function setIndexData(parsed) {
    indexData = parsed || {};
    entriesMap = new Map();
    for (const section of ['cujs', 'benchmarks']) {
      const group = indexData[section];
      if (group && typeof group === 'object') {
        for (const [name, entry] of Object.entries(group)) {
          entriesMap.set(name, entry);
        }
      }
    }
  }

  function ensureIndexSync() {
    if (entriesMap) return;
    if (!readTextSync) return;
    setIndexData(parse(readTextSync(indexUrl)));
  }

  async function ensureIndexAsync() {
    if (entriesMap) return;
    if (readTextSync) {
      ensureIndexSync();
      return;
    }
    if (!readTextAsync) return;
    setIndexData(parse(await readTextAsync(indexUrl)));
  }

  function loadTestConfigSync(testName) {
    ensureIndexSync();
    if (!entriesMap || !entriesMap.has(testName)) {
      return null;
    }
    if (configCache.has(testName)) {
      return configCache.get(testName);
    }
    const entry = entriesMap.get(testName);
    let config = null;
    if (typeof entry === 'string') {
      if (!readTextSync) return null;
      config = parse(readTextSync(new URL(entry, indexUrl)));
    } else if (entry && typeof entry === 'object') {
      config = entry;
    }
    configCache.set(testName, config);
    return config;
  }

  async function loadTestConfigAsync(testName) {
    await ensureIndexAsync();
    if (!entriesMap || !entriesMap.has(testName)) {
      return null;
    }
    if (configCache.has(testName)) {
      return configCache.get(testName);
    }
    const entry = entriesMap.get(testName);
    let config = null;
    if (typeof entry === 'string') {
      const configUrl = new URL(entry, indexUrl);
      const text = readTextSync ?
        readTextSync(configUrl) :
        await readTextAsync(configUrl);
      config = parse(text);
    } else if (entry && typeof entry === 'object') {
      config = entry;
    }
    configCache.set(testName, config);
    return config;
  }

  async function preloadTests(testNames) {
    await ensureIndexAsync();
    if (!entriesMap) return;
    const knownTests = new Set(entriesMap.keys());
    const uniqueBaseTests = new Set();
    for (const rawName of testNames || []) {
      const {test} = parseTestAndVariant(rawName, knownTests);
      if (test && entriesMap.has(test) && !configCache.has(test)) {
        uniqueBaseTests.add(test);
      }
    }
    await Promise.all(
        Array.from(uniqueBaseTests, (baseTest) =>
          loadTestConfigAsync(baseTest).catch((err) => {
            console.warn(`Failed to load config for ${baseTest}:`, err);
            configCache.set(baseTest, null);
          }),
        ),
    );
  }

  function getImportantMetrics(testName) {
    ensureIndexSync();
    const knownTests = entriesMap ? new Set(entriesMap.keys()) : undefined;
    const {test, variant} = parseTestAndVariant(testName, knownTests);
    if (!test) return [];
    const config = configCache.has(test) ?
      configCache.get(test) :
      loadTestConfigSync(test);
    return resolveImportantMetrics(config, variant, indexData?.defaults);
  }

  return {
    preloadTests,
    getImportantMetrics,
  };
}

const defaultLoader = createConfigLoader({
  indexUrl: DEFAULT_INDEX_URL,
  readTextSync: IS_NODE ?
    (url) => nodeFs.readFileSync(nodeFileURLToPath(url), 'utf8') :
    null,
  readTextAsync: IS_NODE ?
    null :
    async (url) => {
      const response = await fetch(url);
      if (!response.ok) {
        throw new Error(`HTTP ${response.status} fetching ${url}`);
      }
      return await response.text();
    },
});

/**
 * Preloads web-tests-config.hjson files for the given test names (no-op for
 * already-cached tests). Call before synchronous lookups in browser runtimes.
 * @param {Iterable<string>} testNames
 * @return {Promise<void>}
 */
export async function loadImportantMetricsForTests(testNames) {
  await defaultLoader.preloadTests(testNames);
}

/**
 * Returns the ordered important_metrics list for a test or "<test> (<variant>)".
 * @param {string} testName
 * @return {string[]}
 */
export function getImportantMetricsFromConfig(testName) {
  return defaultLoader.getImportantMetrics(testName);
}
