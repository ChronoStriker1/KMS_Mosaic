local state = mp.get_opt("kms_resume")
if not state or mp.get_property_bool("shuffle") then return end

local wanted, wanted_pos
local saved = io.open(state)
if saved then
    wanted = saved:read("*l")
    wanted_pos = tonumber(saved:read("*l") or "")
    saved:close()
end

mp.add_hook("on_load", 50, function(hook)
    if not wanted then return end
    hook:defer()
    local count, changed = 0, mp.get_time()
    local timer
    timer = mp.add_periodic_timer(0.05, function()
        local list = mp.get_property_native("playlist")
        if #list ~= count then count, changed = #list, mp.get_time() end
        local target
        for i, entry in ipairs(list) do
            if entry.filename == wanted then target = i - 1 break end
        end
        if not target then
            if mp.get_time() - changed < 1 then return end
            target = wanted_pos and wanted_pos < count and wanted_pos or 0
        end
        timer:kill()
        wanted = nil
        if target ~= mp.get_property_number("playlist-pos") then
            mp.set_property_number("playlist-pos", target)
        end
        hook:cont()
    end)
end)

mp.register_event("file-loaded", function()
    local out, err = io.open(state .. ".tmp", "w")
    if not out then return mp.msg.error(err) end
    out:write(mp.get_property("path"), "\n", mp.get_property("playlist-pos"), "\n")
    out:close()
    os.rename(state .. ".tmp", state)
end)
