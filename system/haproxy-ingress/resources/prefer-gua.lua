-- KIC can reuse a server slot for a different address. Re-read both the
-- address and the runtime weight, including after a reload. Never drain IPv4.
local function reconcile(backend)
    local servers = backend.servers
    local has_v4 = false
    for _, server in pairs(servers) do
        local weight = server:get_weight()
        if server:is_backup() or (weight ~= 0 and weight ~= 1 and weight ~= 256) then
            return -- Respect custom balancing policies.
        end
        if weight > 0 and server:get_addr():match("^%d+%.") and not server:get_stats().status:match("^MAINT") then
            has_v4 = true
        end
    end
    for _, server in pairs(servers) do
        local weight = server:get_weight()
        -- HAProxy's Lua API returns an unbracketed address followed by :port.
        local gua = server:get_addr():match("^[23]%x%x%x:")
        local target = has_v4 and gua and 256 or 1
        if weight > 0 and weight ~= target then
            server:set_weight(tostring(target))
        end
    end
end

core.register_task(function()
    while true do
        for name, backend in pairs(core.backends) do
            if name:find("_svc_", 1, true) then
                reconcile(backend)
            end
        end
        core.msleep(1000)
    end
end)
