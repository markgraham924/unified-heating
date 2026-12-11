from homeassistant.components.sensor import SensorEntity

async def async_setup_entry(hass,entry,add_entities):
    from . import tracking
    add_entities([HeatingStatus(hass.data["unified_heating"][entry.entry_id]),*(await tracking.entities(hass))])

class HeatingStatus(SensorEntity):
    _attr_name="Unified Heating Status"
    _attr_unique_id="unified_heating_status_v1"
    _attr_icon="mdi:radiator"
    _attr_should_poll=False
    _unrecorded_attributes=frozenset({"evaluated_minute"})
    def __init__(self,controller):
        self.controller=controller
    @property
    def native_value(self):
        return self.controller.snapshot.get("mode","observation")
    @property
    def extra_state_attributes(self):
        return self.controller.snapshot
    async def async_added_to_hass(self):
        self.controller.notify=self.async_write_ha_state
    async def async_will_remove_from_hass(self):
        self.controller.notify=lambda:None
