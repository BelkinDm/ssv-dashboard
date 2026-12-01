"""Config flow: one entry, nothing to type — everything else is done on the SSV Dashboard page."""
from __future__ import annotations

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback

from .const import CONF_NOTIFY, CONF_TG_CHAT, CONF_TG_TOKEN, CONF_TIMER_ACTIONS, DOMAIN, NAME


class SSVConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def async_step_user(self, user_input=None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            return self.async_create_entry(title=NAME, data={}, options={CONF_TIMER_ACTIONS: True})
        return self.async_show_form(step_id="user")

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return SSVOptionsFlow()


class SSVOptionsFlow(OptionsFlow):
    async def async_step_init(self, user_input=None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        o = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema({
                vol.Optional(CONF_TIMER_ACTIONS, default=o.get(CONF_TIMER_ACTIONS, True)): bool,
                vol.Optional(CONF_NOTIFY, description={"suggested_value": o.get(CONF_NOTIFY, "")}): str,
                vol.Optional(CONF_TG_TOKEN, description={"suggested_value": o.get(CONF_TG_TOKEN, "")}): str,
                vol.Optional(CONF_TG_CHAT, description={"suggested_value": o.get(CONF_TG_CHAT, "")}): str,
            }),
        )
