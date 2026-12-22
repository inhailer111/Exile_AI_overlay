-- Zero-GPU Headless Path of Building calculator (runs via LuaJIT inside pob-engine/src)
-- Usage: luajit /path/to/pob_calc.lua <build.xml> [optional_test_item.txt]

local xmlPath = arg[1]
local itemPath = arg[2]

local function readAll(path)
  local f, err = io.open(path, "rb")
  if not f then error("Cannot open " .. tostring(path) .. ": " .. tostring(err)) end
  local content = f:read("*a")
  f:close()
  return content
end

local function jsonEscape(s)
  return tostring(s)
    :gsub("\\", "\\\\")
    :gsub('"', '\\"')
    :gsub("\n", "\\n")
    :gsub("\r", "\\r")
    :gsub("\t", "\\t")
end

local function toJson(val)
  local t = type(val)
  if t == "nil" then return "null" end
  if t == "boolean" then return val and "true" or "false" end
  if t == "number" then
    if val ~= val or val == math.huge or val == -math.huge then return "null" end
    return string.format("%.6g", val)
  end
  if t == "string" then return '"' .. jsonEscape(val) .. '"' end
  if t == "table" then
    local parts = {}
    for k, v in pairs(val) do
      table.insert(parts, '"' .. jsonEscape(k) .. '":' .. toJson(v))
    end
    return "{" .. table.concat(parts, ",") .. "}"
  end
  return "null"
end

dofile("HeadlessWrapper.lua")

local xmlText = readAll(xmlPath)
loadBuildFromXML(xmlText, "ExileAIBuild")

local function snapshotStats()
  local out = build.calcsTab.mainOutput or {}
  local keys = {
    "CombinedDPS", "TotalDPS", "FullDPS", "AverageDamage",
    "Speed", "CritChance", "CritMultiplier", "HitChance",
    "Life", "EnergyShield", "Mana", "ManaUnreserved",
    "TotalEHP", "PhysicalMaximumHitTaken", "FireMaximumHitTaken",
    "ColdMaximumHitTaken", "LightningMaximumHitTaken", "ChaosMaximumHitTaken",
    "Evasion", "Armour", "EffectiveSpellSuppressionChance",
    "FireResist", "ColdResist", "LightningResist", "ChaosResist",
    "Str", "Dex", "Int", "EffectiveMovementSpeedMod",
    "SkillTriggerRate", "Cooldown"
  }
  local res = {}
  for _, k in ipairs(keys) do
    if out[k] ~= nil then
      res[k] = out[k]
    end
  end
  return res
end

local baseStats = snapshotStats()
local result = {
  ok = true,
  stats = baseStats,
}

if itemPath and itemPath ~= "" then
  local itemRaw = readAll(itemPath)
  local newItem = new("Item", itemRaw)
  if newItem and newItem.baseName then
    local slotName = newItem:GetPrimarySlot()
    if slotName and build.itemsTab.slots[slotName] then
      build.itemsTab:AddItem(newItem, true)
      build.itemsTab.slots[slotName]:SetSelItemId(newItem.id)
      build.itemsTab:PopulateSlots()
      build.buildFlag = true
      runCallback("OnFrame")
      result.tested_item = newItem.name or newItem.baseName
      result.tested_slot = slotName
      result.after_stats = snapshotStats()
    else
      result.test_warning = "Could not determine target slot for item"
    end
  else
    result.test_warning = "Could not parse item text in PoB"
  end
end

io.write("\n__EXILE_POB_JSON__\n" .. toJson(result) .. "\n")
