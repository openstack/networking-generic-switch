# Copyright 2016 Mirantis, Inc.
#
#    Licensed under the Apache License, Version 2.0 (the "License"); you may
#    not use this file except in compliance with the License. You may obtain
#    a copy of the License at
#
#         http://www.apache.org/licenses/LICENSE-2.0
#
#    Unless required by applicable law or agreed to in writing, software
#    distributed under the License is distributed on an "AS IS" BASIS, WITHOUT
#    WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied. See the
#    License for the specific language governing permissions and limitations
#    under the License.

import abc

from neutron_lib.utils.helpers import parse_mappings
from oslo_concurrency import lockutils
from oslo_config import cfg
from oslo_log import log as logging
from oslo_utils import strutils
import stevedore

from networking_generic_switch import config as gsw_conf
from networking_generic_switch import exceptions as gsw_exc

GENERIC_SWITCH_NAMESPACE = 'generic_switch.devices'
LOG = logging.getLogger(__name__)

# Internal ngs options will not be passed to driver.
#
# These are per-switch options, read from the dynamically-named
# ``[genericswitch:<name>]`` config sections in config.py. Because the group
# names are not known ahead of time, the options cannot be registered with
# oslo.config in the usual way. They are still described as ``cfg.Opt``
# instances so that the option name, default and help text live in a single,
# machine-readable place (usable for documentation generation) rather than as
# code comments. Values are consumed from the raw config in
# GenericSwitchDevice.__init__.
NGS_INTERNAL_OPTS = [
    cfg.StrOpt('ngs_mac_address',
               help='MAC address of the switch. Used to correlate LLDP '
                    'data reported by ironic-python-agent with this device.'),
    cfg.ListOpt('ngs_trunk_ports',
                help='Comma-separated list of names of interfaces to be '
                     'added as trunk ports to each network configured on '
                     'this switch.'),
    cfg.StrOpt('ngs_port_default_vlan',
               help='Default VLAN to configure on a port when it is '
                    'unplugged from a network.'),
    cfg.ListOpt('ngs_physical_networks',
                help='Comma-separated list of physical networks to which '
                     'this switch is mapped.'),
    cfg.ListOpt('ngs_ssh_disabled_algorithms',
                help='Comma-separated list of entries formatted as '
                     '"<type>:<algorithm>", specifying SSH algorithms to '
                     'disable.'),
    cfg.IntOpt('ngs_ssh_connect_timeout', default=60,
               help='Timeout in seconds for establishing an SSH connection '
                    'to the switch.'),
    cfg.IntOpt('ngs_ssh_connect_interval', default=10,
               help='Interval in seconds between SSH connection attempts.'),
    cfg.BoolOpt('ngs_ssh_reuse_connection', default=False,
                help='If True, reuse SSH connections to the switch across '
                     'operations rather than reconnecting each time.'),
    cfg.IntOpt('ngs_max_connections', default=1,
               help='Maximum number of concurrent connections to the '
                    'switch.'),
    cfg.StrOpt('ngs_switchport_mode', default='access',
               help='Switchport mode to configure on ports plugged into a '
                    'network.'),
    cfg.BoolOpt('ngs_disable_inactive_ports', default=False,
                help='If True, disable switch ports that are not in use.'),
    cfg.StrOpt('ngs_network_name_format', default='{network_id}',
               help='String format for the network name to configure on '
                    'switches. Accepts {network_id} and {segmentation_id} '
                    'formatting options.'),
    cfg.BoolOpt('ngs_manage_vlans', default=True,
                help='If False, ngs will not add and delete VLANs from '
                     'switches.'),
    cfg.BoolOpt('ngs_save_configuration', default=True,
                help='If False, ngs will skip saving configuration on '
                     'devices.'),
    cfg.BoolOpt('ngs_batch_requests', default=False,
                help='If True, try to batch up in-flight switch requests.'),
    cfg.FloatOpt('ngs_fake_sleep_min_s',
                 help='Fake device driver: minimum time in seconds to sleep '
                      'per operation.'),
    cfg.FloatOpt('ngs_fake_sleep_max_s',
                 help='Fake device driver: maximum time in seconds to sleep '
                      'per operation.'),
    cfg.FloatOpt('ngs_fake_failure_prob',
                 help='Fake device driver: probability (0.0-1.0) that an '
                      'operation fails.'),
    cfg.ListOpt('ngs_allowed_vlans',
                help='Allow list of VLANs for this switch. Defaults to open; '
                     'setting an empty string blocks all VLANs.'),
    cfg.ListOpt('ngs_allowed_ports',
                help='Allow list of ports for this switch. Defaults to open; '
                     'setting an empty string blocks all ports.'),
    cfg.IntOpt('ngs_max_vlans_per_port',
               help='Maximum number of VLANs which may be configured on a '
                    'single port of this switch. Takes precedence over the '
                    'driver-declared limit. Set to 0 to disable the '
                    'check.'),
    cfg.BoolOpt('ngs_security_groups_enabled', default=False,
                help='Require security groups to be enabled on a per-device '
                     'basis.'),
    cfg.StrOpt('ngs_netconf_target',
               help="Force the NETCONF datastore target ('candidate' or "
                    "'running'). Unset (default) auto-detects from server "
                    "capabilities."),
    cfg.StrOpt('ngs_netconf_save_config',
               help='XML config payload sent via edit-config to the running '
                    'datastore to persist configuration.'),
    cfg.StrOpt('ngs_openconfig_network_instance', default='default',
               help='OpenConfig: L2/L3 forwarding instance for VLANs.'),
    cfg.StrOpt('ngs_port_id_re_sub',
               help='JSON dict {"pattern": "...", "repl": "..."} for regex '
                    'substitution on port IDs from LLDP.'),
    cfg.ListOpt('ngs_openconfig_disabled_properties',
                help='OpenConfig: comma-separated list of disabled '
                     'properties (e.g. "port_mtu").'),
    cfg.BoolOpt('ngs_netconf_confirmed_commit', default=True,
                help='Whether to use confirmed commit when the switch '
                     'advertises it.'),
    cfg.IntOpt('ngs_netconf_confirmed_commit_timeout', default=5,
               help='Rollback timeout in seconds for the tentative '
                    'confirmed commit.'),
    cfg.BoolOpt('ngs_manage_mtu', default=False,
                help='Master toggle for MTU management. Must be True for any '
                     'MTU configuration to take effect. Default False '
                     'preserves the pre-existing behavior of never touching '
                     'port MTU.'),
    cfg.IntOpt('ngs_port_default_mtu',
               help='Default MTU for access/bound ports. Used as a fallback '
                    'when the network MTU is missing/zero and as the reset '
                    'value on port unbind. Neutron ML2 networks always have '
                    'an MTU (DB enforces non-null), but the fallback '
                    'supports standalone usage and direct driver '
                    'invocation.'),
    cfg.IntOpt('ngs_trunk_port_mtu',
               help='MTU to apply on trunk (uplink) ports. Also serves as '
                    'the upper bound for access port MTU validation.'),
    cfg.BoolOpt('ngs_bounce_ports_on_plug', default=False,
                help='If True, bounce (shutdown then no shutdown) ports '
                     'during bind to trigger a carrier drop/raise, '
                     'signalling the host to re-run DHCP. Ports remain UP '
                     'when not bound, preserving LLDP.'),
    cfg.BoolOpt('ngs_port_stp_edge', default=False,
                help='If True, configure ports as STP edge (portfast) '
                     'during bind to skip STP convergence delay.'),
    cfg.BoolOpt('ngs_port_bpdu_guard', default=False,
                help='If True, enable BPDU guard on ports during bind to '
                     'protect against spanning tree loops.'),
    cfg.BoolOpt('ngs_verify_tls', default=True,
                help='TLS certificate verification for HTTP-based '
                     'transports.'),
    cfg.StrOpt('ngs_restconf_scheme', default='https',
               help='URI scheme to use for the RESTCONF transport.'),
    cfg.StrOpt('ngs_restconf_content_type',
               default='application/yang-data+json',
               help='Content-Type header sent with RESTCONF requests.'),
    cfg.StrOpt('ngs_restconf_base_path', default='/restconf/data',
               help='Base path for the RESTCONF data resource.'),
]

# EVPN/multicast options for VXLAN L2VNI. Unlike NGS_INTERNAL_OPTS, these are
# read directly by the VXLAN-capable device drivers (in their __init__ and via
# parse_vxlan_multicast_config) before this base class runs, so they are not
# stored in ngs_config. They are listed here as cfg.Opt instances so that they
# are recognised (rather than flagged as unknown) and can be documented.
NGS_L2VNI_OPTS = [
    cfg.BoolOpt('ngs_evpn_vni_config', default=False,
                help='Enable EVPN VNI control-plane configuration for VXLAN '
                     'L2VNI. Requires ngs_bgp_asn to be set.'),
    cfg.IntOpt('ngs_bgp_asn',
               help='BGP autonomous system number used for EVPN VXLAN L2VNI '
                    'configuration. Required when ngs_evpn_vni_config is '
                    'enabled, and for L2VNI on some drivers.'),
    cfg.StrOpt('ngs_bum_replication_mode', default='ingress-replication',
               help='BUM (broadcast, unknown-unicast, multicast) traffic '
                    'replication mode for VXLAN L2VNI. One of '
                    '"ingress-replication" or "multicast".'),
    cfg.StrOpt('ngs_mcast_group_base',
               help='Base multicast group IPv4 address used to automatically '
                    'derive per-VNI multicast groups when '
                    'ngs_bum_replication_mode is "multicast" '
                    '(e.g. 239.1.1.0).'),
    cfg.StrOpt('ngs_mcast_group_increment', default='vni_last_octet',
               help='Method used to derive per-VNI multicast group addresses '
                    'from ngs_mcast_group_base.'),
    cfg.StrOpt('ngs_mcast_group_map',
               help='Explicit VNI-to-multicast-group mappings as a '
                    'comma-separated list of "<vni>:<group>" entries '
                    '(e.g. "1001:239.1.1.1,1002:239.1.1.2"). Takes precedence '
                    'over automatic derivation.'),
    cfg.StrOpt('ngs_vxlan_interface', default='Vxlan1',
               help='Arista EOS: name of the VXLAN source interface used for '
                    'L2VNI. Replaces the deprecated vxlan_interface option.'),
    cfg.StrOpt('ngs_evpn_route_target', default='auto',
               help='Arista EOS: EVPN route target for L2VNI. Use "auto" '
                    '(the default) to derive it automatically from the VNI.'),
    cfg.ListOpt('ngs_her_flood_list',
                help='Cumulus Linux: global head-end replication (HER) flood '
                     'list, a comma-separated list of remote VTEP IPs used to '
                     'flood BUM traffic.'),
    cfg.StrOpt('ngs_physnet_her_flood',
               help='Cumulus Linux: per-physical-network head-end '
                    'replication (HER) flood lists, formatted as '
                    '"<physnet>:<ip>,<ip>;<physnet>:<ip>,<ip>". Takes '
                    'precedence over ngs_her_flood_list for a given '
                    'physical network.'),
    cfg.StrOpt('ngs_vtep_name',
               help='SONiC: name of the VTEP used for VXLAN L2VNI. Replaces '
                    'the deprecated vtep_name option.'),
    cfg.StrOpt('ngs_nve_interface', default='nve1',
               help='Cisco NX-OS: name of the NVE (network virtualization '
                    'edge) interface used for VXLAN L2VNI.'),
]

EM_SEMAPHORE = 'ngs_device_manager'
DEVICES = {}


@lockutils.synchronized(EM_SEMAPHORE)
def get_devices():
    global DEVICES
    gsw_devices = gsw_conf.get_devices()
    for device_name, device_cfg in gsw_devices.items():
        if device_name in DEVICES:
            continue
        DEVICES[device_name] = device_manager(device_cfg, device_name)
    return DEVICES


def device_manager(device_cfg, device_name=""):
    device_type = device_cfg.get('device_type', '')
    try:
        mgr = stevedore.driver.DriverManager(
            namespace=GENERIC_SWITCH_NAMESPACE,
            name=device_type,
            invoke_on_load=True,
            invoke_args=(device_cfg, device_name),
            on_load_failure_callback=_load_failure_hook
        )
    except stevedore.exception.NoUniqueMatch as exc:
        raise gsw_exc.GenericSwitchEntrypointLoadError(
            ep='.'.join((GENERIC_SWITCH_NAMESPACE, device_type)),
            err=exc)
    return mgr.driver


def _load_failure_hook(manager, entrypoint, exception):
    LOG.error("Driver manager %(manager)s failed to load device plugin "
              "%(entrypoint)s: %(exp)s",
              {'manager': manager, 'entrypoint': entrypoint, 'exp': exception})
    raise gsw_exc.GenericSwitchEntrypointLoadError(
        ep=entrypoint,
        err=exception)


class GenericSwitchDevice(abc.ABC):

    MAX_VLANS_PER_PORT = None
    """Maximum number of VLANs supported on a single port.

    A vendor-specific ASIC limit, encoded by drivers where it is
    documented. None when unknown, in which case no limit is enforced
    unless the operator sets ngs_max_vlans_per_port. Excessive VLAN
    counts on a port can exhaust switch ASIC capacity, after which
    further configuration silently fails to apply. See bug #2169302.
    """

    PLUG_SWITCH_TO_NETWORK = None
    """L2VNI capability flag consumed by the mechanism driver.

    Declares whether the device supports mapping a VLAN to a VXLAN VNI
    (see plug_switch_to_network / unplug_switch_from_network). None
    declares no L2VNI support, in which case the mechanism driver logs
    a warning and skips the mapping instead of failing the port
    binding. Only VXLAN-capable drivers set this to a truthy value,
    together with their implementation. See bug #2190877.
    """

    def __init__(self, device_cfg, device_name=""):
        self.ngs_config = {}
        self.config = {}
        self.device_name = device_name
        # Do not expose NGS internal options to device config.
        for opt in NGS_INTERNAL_OPTS:
            if opt.name in device_cfg.keys():
                # Values are stored as read from config (raw strings). The
                # consuming helpers below handle any type coercion.
                self.ngs_config[opt.name] = device_cfg.pop(opt.name)
            elif opt.default is not None:
                self.ngs_config[opt.name] = opt.default
        # VXLAN L2VNI options are consumed directly by the VXLAN-capable
        # device drivers (in their __init__ and via
        # parse_vxlan_multicast_config) before this base __init__ runs. Drop
        # them here so they are recognised rather than flagged as unknown
        # below, and are not forwarded to the driver.
        for opt in NGS_L2VNI_OPTS:
            device_cfg.pop(opt.name, None)
        # Ignore any other option starting with 'ngs_' (to avoid passing
        # these options to Netmiko)
        for opt_name in [o for o in device_cfg.keys() if o.startswith("ngs_")]:
            LOG.warning("Ignoring unknown option '%(opt_name)s' for "
                        "device %(device)s",
                        {'opt_name': opt_name, 'device': self.device_name})
            device_cfg.pop(opt_name)

        self.config = device_cfg

        self._validate_network_name_format()

    @property
    def support_trunk_on_ports(self):
        return False

    @property
    def support_trunk_on_bond_ports(self):
        return False

    @property
    def trunk_vlans_converge(self):
        """Whether trunk VLAN list should be fully converged on each operation.

        When True, the mechanism driver queries the Neutron DB for all VLAN
        segments on the physical network and passes the complete set
        via the physnet_vlans parameter.
        """
        return False

    def _validate_network_name_format(self):
        """Validate the network name format configuration option."""
        network_name_format = self.ngs_config['ngs_network_name_format']
        # The format can include '{network_id}' and '{segmentation_id}'.
        try:
            network_name_format.format(network_id='dummy',
                                       segmentation_id='dummy')
        except (IndexError, KeyError):
            raise gsw_exc.GenericSwitchNetworkNameFormatInvalid(
                name_format=network_name_format)

    def get_trunk_ports(self):
        """Return a list of trunk ports on this switch."""
        trunk_ports = self.ngs_config.get('ngs_trunk_ports')
        if not trunk_ports:
            return []
        return [port.strip() for port in trunk_ports.split(',')]

    def _get_port_default_vlan(self):
        """Return a default vlan of switch's interface if you specify."""
        return self.ngs_config.get('ngs_port_default_vlan', None)

    def _manage_mtu(self):
        """Return whether MTU management is enabled."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_manage_mtu'])

    def _get_port_default_mtu(self):
        """Return the default MTU for access ports, or None."""
        mtu = self.ngs_config.get('ngs_port_default_mtu')
        if mtu is not None:
            return int(mtu)
        return None

    def _get_trunk_port_mtu(self):
        """Return the MTU for trunk ports, or None."""
        mtu = self.ngs_config.get('ngs_trunk_port_mtu')
        if mtu is not None:
            return int(mtu)
        return None

    def get_physical_networks(self):
        """Return a list of physical networks mapped to this switch."""
        physnets = self.ngs_config.get('ngs_physical_networks')
        if not physnets:
            return []
        return [net.strip() for net in physnets.split(',')]

    def _disable_inactive_ports(self):
        """Return whether inactive ports should be disabled."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_disable_inactive_ports'])

    def _bounce_ports_on_plug(self):
        """Return whether ports should be bounced during bind."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_bounce_ports_on_plug'])

    def _port_stp_edge(self):
        """Return whether ports should be configured as STP edge."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_port_stp_edge'])

    def _port_bpdu_guard(self):
        """Return whether BPDU guard should be enabled on ports."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_port_bpdu_guard'])

    def _get_save_configuration(self):
        """Return whether configuration should be saved on device."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_save_configuration'])

    def _get_network_name(self, network_id, segmentation_id):
        """Return a network name to configure on switches.

        :param network_id: ID of the network.
        :param segmentation_id: segmentation ID of the network.
        :returns: a formatted network name.
        """
        network_name_format = self.ngs_config['ngs_network_name_format']
        return network_name_format.format(network_id=network_id,
                                          segmentation_id=segmentation_id)

    def _get_ssh_disabled_algorithms(self):
        """Return a dict of SSH algorithms to disable.

        The dict is in a suitable format for feeding to Netmiko/Paramiko.
        """
        algorithms = self.ngs_config.get('ngs_ssh_disabled_algorithms')
        if not algorithms:
            return {}
        # Builds a dict: keys are types, values are list of algorithms
        return parse_mappings(algorithms.split(','), unique_keys=False,
                              unique_values=False)

    def _do_vlan_management(self):
        """Check if drivers should add and remove VLANs from switches."""
        return strutils.bool_from_string(self.ngs_config['ngs_manage_vlans'])

    def _batch_requests(self):
        """Return whether to batch up requests to the switch."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_batch_requests'])

    def _reuse_connection(self):
        """Return whether to reuse ssh connections."""
        return strutils.bool_from_string(
            self.ngs_config['ngs_ssh_reuse_connection'])

    def _get_allowed_vlans(self):
        allowed_vlans = self.ngs_config.get('ngs_allowed_vlans')
        if allowed_vlans is None:
            return None
        return allowed_vlans.split(',')

    def _get_allowed_ports(self):
        allowed_ports = self.ngs_config.get('ngs_allowed_ports')
        if allowed_ports is None:
            return None
        return allowed_ports.split(',')

    def is_allowed(self, port_id, segmentation_id):
        is_port_id_allowed = True
        allowed_ports = self._get_allowed_ports()
        if allowed_ports is not None:
            is_port_id_allowed = port_id in allowed_ports
            LOG.debug("Port %(port_id)s allowed: %(is_port_id_allowed)s",
                      {"port_id": port_id,
                       "is_port_id_allowed": is_port_id_allowed})

        is_vlan_allowed = True
        allowed_vlans = self._get_allowed_vlans()
        if allowed_vlans is not None:
            is_vlan_allowed = str(segmentation_id) in allowed_vlans
            LOG.debug("VLAN %(vlan)s allowed: %(is_allowed)s",
                      {"vlan": segmentation_id,
                       "is_allowed": is_vlan_allowed})

        return is_port_id_allowed and is_vlan_allowed

    def get_max_vlans_per_port(self):
        """Return the maximum number of VLANs allowed on a port.

        The operator-configured ngs_max_vlans_per_port takes precedence
        over the driver-declared MAX_VLANS_PER_PORT. A value of 0 or
        less disables the check.

        :returns: The maximum number of VLANs per port, or None when
                  no limit should be enforced.
        """
        max_vlans = self.ngs_config.get('ngs_max_vlans_per_port')
        if max_vlans is None:
            max_vlans = self.MAX_VLANS_PER_PORT
        if max_vlans is None:
            return None
        max_vlans = int(max_vlans)
        if max_vlans <= 0:
            # Explicitly disabled by the operator.
            return None
        return max_vlans

    def get_port_vlans(self, port_id):
        """Return the VLANs currently configured on a switch port.

        Used by the mechanism driver to pre-flight per-port VLAN
        limits on uplink trunk ports (ngs_trunk_ports), where Neutron
        cannot know the running configuration of the switch. See
        bug #2169302.

        This is a read-only operation and should not acquire locks.

        Implementations should:

        - Query the switch directly (not rely on cached state)
        - Return every VLAN ID configured on the port, covering both
          the access/native VLAN and trunk allowed VLANs
        - Return None when the driver does not support querying the
          VLANs on a port, in which case per-port VLAN limits cannot
          be enforced on uplink trunk ports

        :param port_id: The name of the switch interface
        :returns: A collection of VLAN IDs configured on the port, or
                  None when the driver does not support the query.
        """
        return None

    @abc.abstractmethod
    def add_network(self, segmentation_id, network_id, physnet_vlans=None):
        """Create a network (VLAN) on the switch.

        When physnet_vlans is provided, drivers can converge the full set of
        trunk VLANs in a single operation rather than making incremental
        changes.

        :param segmentation_id: VLAN ID of the network.
        :param network_id: UUID of the Neutron network.
        :param physnet_vlans: Optional set of all VLAN segmentation IDs that
            should exist on the switch's physical networks.
        """
        pass

    @abc.abstractmethod
    def del_network(self, segmentation_id, network_id, physnet_vlans=None):
        """Delete a network (VLAN) from the switch.

        When physnet_vlans is provided, drivers can converge the full set of
        trunk VLANs in a single operation rather than making incremental
        changes.

        :param segmentation_id: VLAN ID of the network.
        :param network_id: UUID of the Neutron network.
        :param physnet_vlans: Optional set of all VLAN segmentation IDs that
            should remain on the switch's physical networks.
        """
        pass

    @abc.abstractmethod
    def plug_switch_to_network(self, vni: int, segmentation_id: int,
                               physnet: str = None):
        """Configure L2VNI mapping on the switch.

        In VXLAN L2VNI scenarios with hierarchical port binding, Neutron
        creates a VXLAN network (top segment) and dynamically allocates a
        local VLAN (bottom segment) on each switch. This method maps the
        VLAN to the VNI on the switch fabric.

        Called during port binding when both conditions are met:
        - Top bound segment is VXLAN
        - Bottom bound segment is VLAN

        For switches that don't support VXLAN, this can be left as None
        (will log a warning but not fail).

        :param vni: The VXLAN Network Identifier
        :param segmentation_id: VLAN ID to map to the VNI
        :param physnet: Physical network name for per-physnet configuration
                        (optional, for future use).
        :raises: GenericSwitchConfigException on configuration failure
        """
        pass

    @abc.abstractmethod
    def unplug_switch_from_network(self, vni: int, segmentation_id: int,
                                   physnet: str = None):
        """Remove L2VNI mapping from the switch.

        Removes the VNI-to-VLAN mapping when the last port on a VLAN is
        unplugged. Called automatically by the cleanup logic in
        _unplug_port_from_segment() after verifying no ports remain via
        vlan_has_ports().

        Should be idempotent - safely handle cases where the VNI is
        already removed.

        Example (Cisco NX-OS):
            interface nve1
              no member vni 5000
            vlan 100
              no vn-segment

        :param vni: The VXLAN Network Identifier to remove
        :param segmentation_id: VLAN ID from which to remove the VNI mapping
        :param physnet: Physical network name (optional, for signature
                        consistency)
        :raises: GenericSwitchConfigException on configuration failure
        """
        pass

    @abc.abstractmethod
    def vlan_has_ports(self, segmentation_id: int) -> bool:
        """Check if a VLAN has any switch ports currently assigned.

        Used by L2VNI cleanup logic to determine if it's safe to remove
        the VNI mapping. The VNI should only be removed when no ports
        remain on the VLAN.

        This is a read-only operation and should not acquire locks.

        Implementations should:

        - Query the switch directly (not rely on cached state)
        - Return True if the VLAN has any ports (access or trunk)
        - Return True on error (conservative - prevents accidental removal)
        - Return True if query command is not implemented

        :param segmentation_id: VLAN ID to check
        :returns: True if VLAN has ports assigned, False if empty
        """
        pass

    @abc.abstractmethod
    def vlan_has_vni(self, segmentation_id: int, vni: int) -> bool:
        """Check if a VLAN already has a specific VNI mapping configured.

        Used for idempotency during port binding to avoid reconfiguring
        the same VNI mapping multiple times when multiple ports bind to
        the same VXLAN network.

        This is a read-only operation and should not acquire locks.

        Implementations should:

        - Query the switch directly (not rely on cached state)
        - Return True only if this exact VNI is configured on this VLAN
        - Return False on error (will attempt to configure)
        - Return False if query command is not implemented

        :param segmentation_id: VLAN ID to check
        :param vni: VNI to check for
        :returns: True if VLAN has this VNI configured, False otherwise
        """
        pass

    @abc.abstractmethod
    def plug_port_to_network(self, port_id, segmentation_id,
                             trunk_details=None, default_vlan=None,
                             mtu=None):
        """Plug port into network.

        :param port_id: The name of the switch interface
        :param segmentation_id: VLAN identifier of the network used as access
               or native VLAN for port.

        :param trunk_details: trunk information if port is a part of trunk
        :param default_vlan: Default VLAN identifier if port is not configured
        :param mtu: MTU to set on the port, overrides config default
        """
        pass

    @abc.abstractmethod
    def delete_port(self, port_id, segmentation_id, trunk_details=None,
                    default_vlan=None, mtu=None):
        """Delete port from specific network.

        :param port_id: The name of the switch interface
        :param segmentation_id: VLAN identifier of the network used as access
               or native VLAN for port.

        :param trunk_details: trunk information if port is a part of trunk
        :param default_vlan: Default VLAN identifier if port is not configured
        :param mtu: MTU to reset on the port, overrides config default
        """
        pass

    def plug_bond_to_network(self, bond_id, segmentation_id,
                             trunk_details=None, default_vlan=None,
                             mtu=None):
        """Plug bond port into network.

        :param port_id: The name of the switch interface
        :param segmentation_id: VLAN identifier of the network used as access
               or native VLAN for port.

        :param trunk_details: trunk information if port is a part of trunk
        :param default_vlan: Default VLAN identifier if port is not configured
        :param mtu: MTU to set on the port, overrides config default
        """
        kwargs = {}
        if trunk_details:
            kwargs["trunk_details"] = trunk_details
        if default_vlan:
            kwargs["default_vlan"] = default_vlan
        if mtu:
            kwargs["mtu"] = mtu
        # Fall back to interface method.
        return self.plug_port_to_network(bond_id, segmentation_id, **kwargs)

    def unplug_bond_from_network(self, bond_id, segmentation_id,
                                 trunk_details=None, default_vlan=None,
                                 mtu=None):
        """Unplug bond port from network.

        :param port_id: The name of the switch interface
        :param segmentation_id: VLAN identifier of the network used as access
               or native VLAN for port.

        :param trunk_details: trunk information if port is a part of trunk
        :param default_vlan: Default VLAN identifier if port is not configured
        :param mtu: MTU to reset on the port, overrides config default
        """
        kwargs = {}
        if trunk_details:
            kwargs["trunk_details"] = trunk_details
        if default_vlan:
            kwargs["default_vlan"] = default_vlan
        if mtu:
            kwargs["mtu"] = mtu
        # Fall back to interface method.
        return self.delete_port(bond_id, segmentation_id, **kwargs)

    @abc.abstractmethod
    def add_subports_on_trunk(self, binding_profile, port_id, subports,
                              trunk_details=None):
        """Allow subports on trunk

        :param binding_profile: Binding profile of parent port
        :param port_id: The name of the switch port from
               Local Link Information
        :param subports: List with subports objects.
        :param trunk_details: Full trunk details dict from the parent port,
               including all sub_ports. Used by convergence-capable drivers
               to replace the entire trunk VLAN set atomically.
        """
        pass

    @abc.abstractmethod
    def del_subports_on_trunk(self, binding_profile, port_id, subports,
                              trunk_details=None):
        """Remove subports from trunk

        :param binding_profile: Binding profile of parent port
        :param port_id: The name of the switch port from
               Local Link Information
        :param subports: List with subports objects.
        :param trunk_details: Full trunk details dict from the parent port,
               including remaining sub_ports after deletion. Used by
               convergence-capable drivers to replace the entire trunk
               VLAN set atomically.
        """
        pass

    @abc.abstractmethod
    def add_security_group(self, sg):
        """Add a security group to a switch

        :param sg: Security group object including rules
        """
        pass

    @abc.abstractmethod
    def update_security_group(self, sg):
        """Updates an existing a security group on a switch

        Rules may have been added or deleted so the driver
        needs to update the switch state to accurately reflect
        the provided security group.

        :param sg: Security group object including rules
        """
        pass

    @abc.abstractmethod
    def del_security_group(self, sg_id):
        """Delete a security group

        :param sg_id: Security group ID
        """
        pass

    @abc.abstractmethod
    def bind_security_group(self, sg, port_id, port_ids):
        """Apply a security group to a port

        The rules in the provided security group will also be
        used to assert the state with the switch.

        :param sg: Security group object including rules
        :param port_id: Name of switch port to bind group to
        :param port_ids: Names of all switch ports currently
                         bound to this group
        """
        pass

    @abc.abstractmethod
    def unbind_security_group(self, sg_id, port_id, port_ids):
        """Remove a bound security group from a port

        :param sg_id: ID of security group to unbind
        :param port_id: Name of switch port to unbind group from
        :param port_ids: Names of all switch ports currently
                         bound to this group
        """
        pass
