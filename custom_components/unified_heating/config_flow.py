from homeassistant import config_entries
from homeassistant.core import callback
import voluptuous as vol
from .policy import AWAY_DISTANCE_MILES, BOSCH, FIXED_TARGETS, LINKS
DOMAIN="unified_heating"

class HeatingFlow(config_entries.ConfigFlow, domain=DOMAIN):
    VERSION=1
    async def async_step_user(self,user_input=None):
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        return self.async_create_entry(title="Unified Heating",data={})
    @staticmethod
    @callback
    def async_get_options_flow(config_entry):
        return HeatingOptions()

class HeatingOptions(config_entries.OptionsFlow):
    async def async_step_init(self,user_input=None):
        if user_input is not None:
            return self.async_create_entry(title="",data=user_input)
        o=self.config_entry.options
        f={}
        f[vol.Required("away_distance_miles",default=o.get("away_distance_miles",AWAY_DISTANCE_MILES))]=vol.All(vol.Coerce(float),vol.Range(min=0.1))
        for room,(link,offset) in LINKS.items():
            f[vol.Required(room+"_link",default=o.get(room+"_link",link))]=vol.In((*BOSCH,"disabled"))
            f[vol.Required(room+"_offset",default=o.get(room+"_offset",offset))]=vol.All(vol.Coerce(float),vol.Range(min=-5,max=5))
            f[vol.Required(room+"_boost_max",default=o.get(room+"_boost_max",30))]=vol.All(vol.Coerce(int),vol.Range(min=1,max=30))
        for room in ("front_ensuite","rear_ensuite","utility"):
            f[vol.Optional(room+"_shower",default=o.get(room+"_shower",""))]=str
        f[vol.Optional("utility_air",default=o.get("utility_air",""))]=str
        for room,target in FIXED_TARGETS.items():
            field=room+"_target"
            f[vol.Required(field,default=o.get(field,target))]=vol.All(vol.Coerce(float),vol.Range(min=5,max=30))
        return self.async_show_form(step_id="init",data_schema=vol.Schema(f))
