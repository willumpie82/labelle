# Import device-specific DymoLabeler subclasses so DymoLabeler.for_device's
# __subclasses__() lookup finds them -- a subclass is only registered once
# its defining module has actually been imported.
from labelle.lib.devices.dymo_labelmanager_wireless_pnp import (  # noqa: F401
    DymoLabelManagerWirelessPnP,
)
