var SEP = "\u0000";

function tableKey(db, table) {
  return String(db) + SEP + String(table);
}

function columnKey(name) {
  return String(name).toLowerCase();
}

function sortNumbers(values) {
  return values.sort(function (left, right) {
    return left - right;
  });
}

function compareArrays(left, right) {
  var length = Math.min(left.length, right.length);
  for (var index = 0; index < length; index += 1) {
    if (left[index] < right[index]) {
      return -1;
    }
    if (left[index] > right[index]) {
      return 1;
    }
  }
  return left.length - right.length;
}

function newSource(selected) {
  return {
    selected: Boolean(selected),
    tableMode: "all",
    tables: new Map(),
    unrestrictedDatabases: new Set(),
  };
}

function cloneTables(tables) {
  var out = new Map();
  tables.forEach(function (entry, key) {
    out.set(key, {
      db: entry.db,
      table: entry.table,
      columnsMode: entry.columnsMode,
      columns: new Map(entry.columns),
    });
  });
  return out;
}

function newTableEntry(db, table) {
  return {
    db: String(db),
    table: String(table),
    columnsMode: "all",
    columns: new Map(),
  };
}

// Reject damaged templates and incomplete copy responses before hydrate can
// discard a restriction. A saved global grant always contains three empty lists.
export function validScopeSnapshot(raw) {
  if (!Array.isArray(raw?.datasources)) return false;
  const ids = new Set(raw.datasources);
  if (raw.datasources.some(id => !Number.isSafeInteger(id) || id <= 0)) return false;
  if (!ids.size) {
    return Array.isArray(raw.tables) && !raw.tables.length &&
      Array.isArray(raw.columns) && !raw.columns.length &&
      !("unrestricted_tables" in raw) && !("unrestricted_databases" in raw);
  }
  const { tables = [], columns = [], unrestricted_tables: sources = [],
    unrestricted_databases: databases = [] } = raw;
  if (![tables, columns, sources, databases].every(Array.isArray)) return false;
  const path = (row, length) => Array.isArray(row) && row.length === length &&
    ids.has(row[0]) && row.slice(1).every(name => typeof name === "string" && name.trim());
  if (!sources.every(id => ids.has(id)) || !databases.every(row => path(row, 2))) return false;
  const allSources = new Set(sources);
  const allDatabases = new Set(databases.map(row => JSON.stringify(row)));
  if (databases.some(([id]) => allSources.has(id))) return false;
  const selected = new Set();
  for (const row of tables) {
    if (!path(row, 3) || allSources.has(row[0]) || allDatabases.has(JSON.stringify(row.slice(0, 2)))) {
      return false;
    }
    selected.add(JSON.stringify(row));
  }
  return columns.every(row => path(row, 4) && selected.has(JSON.stringify(row.slice(0, 3))));
}

function hydrate(raw) {
  var sources = new Map();
  var rawDatasources = Array.isArray(raw && raw.datasources)
    ? raw.datasources
    : [];
  var rawTables = Array.isArray(raw && raw.tables) ? raw.tables : [];
  var rawColumns = Array.isArray(raw && raw.columns) ? raw.columns : [];
  var rawUnrestricted =
    raw && Array.isArray(raw.unrestricted_tables)
      ? raw.unrestricted_tables
      : null;
  var rawUnrestrictedDatabases =
    raw && Array.isArray(raw.unrestricted_databases)
      ? raw.unrestricted_databases
      : [];

  var databaseGrants = new Map();
  rawUnrestrictedDatabases.forEach(function (item) {
    if (!Array.isArray(item) || item.length !== 2) {
      return;
    }
    var id = Number(item[0]);
    if (!Number.isInteger(id) || id <= 0) {
      return;
    }
    if (!databaseGrants.has(id)) {
      databaseGrants.set(id, []);
    }
    databaseGrants.get(id).push(String(item[1]));
  });

  var explicitTables = new Map();
  rawTables.forEach(function (item) {
    if (!Array.isArray(item) || item.length !== 3) {
      return;
    }
    var id = Number(item[0]);
    if (!Number.isInteger(id) || id <= 0) {
      return;
    }
    if (!explicitTables.has(id)) {
      explicitTables.set(id, []);
    }
    explicitTables.get(id).push(item);
  });

  var ownerIds = [];
  function addOwner(value) {
    var id = Number(value);
    if (Number.isInteger(id) && id > 0 && ownerIds.indexOf(id) === -1) {
      ownerIds.push(id);
    }
  }
  rawDatasources.forEach(addOwner);
  explicitTables.forEach(function (items, id) {
    addOwner(id);
  });
  databaseGrants.forEach(function (items, id) {
    addOwner(id);
  });
  rawColumns.forEach(function (item) {
    if (Array.isArray(item)) {
      addOwner(item[0]);
    }
  });

  ownerIds.forEach(function (id) {
    var source = newSource(true);
    var tables = explicitTables.get(id) || [];
    var grants = databaseGrants.get(id) || [];
    // Legacy grants imply all tables only when the entire scope has no table entries.
    if (rawUnrestricted?.includes(id)) {
      source.tableMode = "all";
    } else if (tables.length || grants.length) {
      source.tableMode = "list";
    } else if (rawUnrestricted || Array.isArray(raw?.unrestricted_databases) || rawTables.length) {
      source.tableMode = "none";
    } else {
      source.tableMode = "all";
    }
    if (source.tableMode !== "all") {
      source.unrestrictedDatabases = new Set(grants);
    }
    tables.forEach(function (item) {
      var db = String(item[1]);
      var table = String(item[2]);
      source.tables.set(tableKey(db, table), newTableEntry(db, table));
    });
    sources.set(id, source);
  });

  rawColumns.forEach(function (item) {
    if (!Array.isArray(item) || item.length !== 4) {
      return;
    }
    var id = Number(item[0]);
    if (!Number.isInteger(id) || id <= 0) {
      return;
    }
    var source = sources.get(id);
    if (!source) {
      source = newSource(true);
      source.tableMode = "list";
      sources.set(id, source);
    }
    if (source.tableMode === "all") {
      source.tableMode = "list";
    }
    var key = tableKey(item[1], item[2]);
    var entry = source.tables.get(key);
    if (!entry) {
      entry = newTableEntry(item[1], item[2]);
      source.tables.set(key, entry);
    }
    entry.columnsMode = "list";
    entry.columns.set(columnKey(item[3]), String(item[3]));
  });

  var restricted = Boolean(
    rawDatasources.length ||
      rawTables.length ||
      rawColumns.length ||
      (rawUnrestricted && rawUnrestricted.length) ||
      rawUnrestrictedDatabases.length
  );
  return { mode: restricted ? "specified" : "all", sources: sources };
}

// ---------------------------------------------------------------- collect

function collectScope(state) {
  if (state.mode === "all") {
    return { datasources: [], tables: [], columns: [] };
  }
  var datasources = [];
  var unrestricted = [];
  var unrestrictedDatabases = [];
  var tables = [];
  var columns = [];

  state.sources.forEach(function (source, id) {
    if (!source.selected) {
      return;
    }
    datasources.push(id);
    if (source.tableMode === "all") {
      unrestricted.push(id);
      return;
    }
    if (source.tableMode !== "list") {
      return;
    }
    source.unrestrictedDatabases.forEach(function (db) {
      unrestrictedDatabases.push([id, db]);
    });
    source.tables.forEach(function (entry) {
      tables.push([id, entry.db, entry.table]);
      if (entry.columnsMode === "list" && entry.columns.size) {
        Array.from(entry.columns.values())
          .sort()
          .forEach(function (name) {
            columns.push([id, entry.db, entry.table, name]);
          });
      }
    });
  });

  sortNumbers(datasources);
  sortNumbers(unrestricted);
  unrestrictedDatabases.sort(compareArrays);
  tables.sort(compareArrays);
  columns.sort(compareArrays);
  return {
    datasources: datasources,
    tables: tables,
    columns: columns,
    unrestricted_tables: unrestricted,
    unrestricted_databases: unrestrictedDatabases,
  };
}

function parsePermissions(payload) {
  var unrestricted = Array.isArray(payload.unrestricted_tables)
    ? payload.unrestricted_tables
    : [];
  var unrestrictedDatabases = Array.isArray(payload.unrestricted_databases)
    ? payload.unrestricted_databases
    : [];
  var restricted = Boolean(
    payload.datasources.length ||
      payload.tables.length ||
      payload.columns.length ||
      unrestricted.length ||
      unrestrictedDatabases.length
  );
  var tables = new Map();
  payload.tables.forEach(function (item) {
    tables.set(item[0] + SEP + item[1] + SEP + item[2], null);
  });
  payload.columns.forEach(function (item) {
    var key = item[0] + SEP + item[1] + SEP + item[2];
    var set = tables.get(key);
    if (!(set instanceof Set)) {
      set = new Set();
      tables.set(key, set);
    }
    set.add(String(item[3]).toLowerCase());
  });
  var allDatabases = new Set();
  unrestrictedDatabases.forEach(function (item) {
    if (Array.isArray(item) && item.length === 2) {
      allDatabases.add(item[0] + SEP + item[1]);
    }
  });
  return {
    all: !restricted,
    datasources: new Set(payload.datasources),
    allTables: new Set(unrestricted),
    allDatabases: allDatabases,
    tables: tables,
  };
}

function isExpansion(previous, next) {
  if (previous.all) {
    return false;
  }
  if (next.all) {
    return true;
  }
  var expanded = false;
  next.datasources.forEach(function (id) {
    if (!previous.datasources.has(id)) {
      expanded = true;
    }
  });
  next.allTables.forEach(function (id) {
    if (!previous.allTables.has(id)) {
      expanded = true;
    }
  });
  next.allDatabases.forEach(function (_value, key) {
    if (!previous.allTables.has(Number(key.split(SEP)[0])) && !previous.allDatabases.has(key)) {
      expanded = true;
    }
  });
  next.tables.forEach(function (columns, key) {
    if (expanded) {
      return;
    }
    var parts = String(key).split(SEP);
    var id = Number(parts[0]);
    var databaseKey = id + SEP + parts[1];
    if (next.allTables.has(id) || next.allDatabases.has(databaseKey)) {
      return;
    }
    // The original scope granted the whole database: any table or column there was already accessible, so this is not a widening.
    if (previous.allTables.has(id) || previous.allDatabases.has(databaseKey)) {
      return;
    }
    if (!previous.tables.has(key)) {
      expanded = true;
      return;
    }
    var previousColumns = previous.tables.get(key);
    if (previousColumns === null) {
      return;
    }
    if (columns === null) {
      expanded = true;
      return;
    }
    columns.forEach(function (name) {
      if (!previousColumns.has(name)) {
        expanded = true;
      }
    });
  });
  return expanded;
}

export { newSource, tableKey, columnKey, compareArrays, cloneTables, newTableEntry, hydrate, collectScope, parsePermissions, isExpansion };
