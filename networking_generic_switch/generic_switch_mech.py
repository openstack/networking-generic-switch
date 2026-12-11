# Copyright 2015 Mirantis, Inc.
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

import sys

from neutron.db import provisioning_blocks
from neutron.db import segments_db
from neutron.objects import network as network_obj
from neutron_lib.api.definitions import portbindings
from neutron_lib.callbacks import resources
from neutron_lib import constants as const
from neutron_lib import exceptions as n_exc
from neutron_lib.plugins import directory
from neutron_lib.plugins.ml2 import api
from oslo_log import log as logging

from networking_generic_switch import devices
from networking_generic_switch.devices import utils as device_utils
from networking_generic_switch import exceptions as ngs_exc
from networking_generic_switch import trunk_driver
from networking_generic_switch import utils as ngs_utils
from networking_generic_switch import validation

LOG = logging.getLogger(__name__)

GENERIC_SWITCH_ENTITY = 'GENERICSWITCH'


class GenericSwitchDriver(api.MechanismDriver):

    @property
    def connectivity(self):
        return portbindings.CONNECTIVITY_L2

    def initialize(self):
        """Perform driver initialization.

        Called after all drivers have been loaded and the database has
        been initialized. No abstract methods defined below will be
        called prior to this method being called.
        """

        self.vif_details = {portbindings.VIF_DETAILS_CONNECTIVITY:
                            portbindings.CONNECTIVITY_L2}

        self.switches = devices.get_devices()

        LOG.info('Devices %s have been loaded', self.switches.keys())
        if not self.switches:
            LOG.error('No devices have been loaded')

        self.trunk_driver = trunk_driver.GenericSwitchTrunkDriver.create(self)

    def create_network_precommit(self, context):
        """Allocate resources for a new network.

        :param context: NetworkContext instance describing the new
            network.

        Create a new network, allocating resources as necessary in the
        database. Called inside transaction context on session. Call
        cannot block.  Raising an exception will result in a rollback
        of the current transaction.
        """
        pass

    def create_network_postcommit(self, context):
        """Create a network.

        :param context: NetworkContext instance describing the new
            network.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Raising an exception will
        cause the deletion of the resource.
        """

        network = context.current
        network_id = network['id']
        provider_type = network.get('provider:network_type')
        segmentation_id = network.get('provider:segmentation_id')
        physnet = network.get('provider:physical_network')

        if provider_type != 'vlan' or not segmentation_id:
            return

        segmentation_id = int(segmentation_id)

        # Create vlan on all switches from this driver
        physnet_vlans_cache = {}
        for switch_name, switch in self._get_devices_by_physnet(physnet):
            physnet_vlans = None
            if switch.trunk_vlans_converge and switch.get_trunk_ports():
                switch_physnets = frozenset(switch.get_physical_networks())
                if switch_physnets not in physnet_vlans_cache:
                    physnet_vlans_cache[switch_physnets] = (
                        self._get_physnet_vlans(context._plugin_context,
                                                list(switch_physnets)))
                physnet_vlans = physnet_vlans_cache[switch_physnets]
            # NOTE(TheJulia|hjensas): Rejecting the request here prevents
            # exhaustion of the switch ASIC's per-port VLAN capacity.
            # - Merge-mode drivers are queried for the VLANs already on
            #   their uplink trunk ports.
            # - Converge drivers are counted from the VLAN set the same
            #   operation writes. See bug #2169302.
            try:
                self._check_trunk_port_vlan_limits(
                    switch, switch_name, segmentation_id,
                    physnet_vlans=physnet_vlans)
            except ngs_exc.GenericSwitchVlanLimitExceeded as e:
                LOG.error("Rejecting network %(net_id)s on device "
                          "%(switch)s: %(exc)s",
                          {'net_id': network_id,
                           'switch': switch_name,
                           'exc': e})
                raise
            try:
                switch.add_network(segmentation_id, network_id,
                                   physnet_vlans=physnet_vlans)
            except Exception as e:
                LOG.error("Failed to create network %(net_id)s "
                          "on device: %(switch)s, reason: %(exc)s",
                          {'net_id': network_id,
                           'switch': switch_name,
                           'exc': e})
                raise
            else:
                LOG.info('Network %(net_id)s has been added on device '
                         '%(device)s', {'net_id': network['id'],
                                        'device': switch_name})

    def update_network_precommit(self, context):
        """Update resources of a network.

        :param context: NetworkContext instance describing the new
             state of the network, as well as the original state prior
             to the update_network call.

        Update values of a network, updating the associated resources
        in the database. Called inside transaction context on session.
        Raising an exception will result in rollback of the
        transaction.

        update_network_precommit is called for all changes to the
        network state. It is up to the mechanism driver to ignore
        state or state changes that it does not know or care about.

        """
        pass

    def update_network_postcommit(self, context):
        """Update a network.

        :param context: NetworkContext instance describing the new
            state of the network, as well as the original state prior
            to the update_network call.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Raising an exception will
        cause the deletion of the resource.

        update_network_postcommit is called for all changes to the
        network state.  It is up to the mechanism driver to ignore
        state or state changes that it does not know or care about.
        """
        pass

    def delete_network_precommit(self, context):
        """Delete resources for a network.

        :param context: NetworkContext instance describing the current
            state of the network, prior to the call to delete it.

        Delete network resources previously allocated by this
        mechanism driver for a network. Called inside transaction
        context on session. Runtime errors are not expected, but
        raising an exception will result in rollback of the
        transaction.
        """
        pass

    def delete_network_postcommit(self, context):
        """Delete a network.

        :param context: NetworkContext instance describing the current
            state of the network, prior to the call to delete it.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Runtime errors are not
        expected, and will not prevent the resource from being
        deleted.
        """
        network = context.current
        provider_type = network.get('provider:network_type')
        segmentation_id = network.get('provider:segmentation_id')
        physnet = network.get('provider:physical_network')

        if provider_type != 'vlan' or not segmentation_id:
            return

        segmentation_id = int(segmentation_id)

        # Delete vlan on all switches from this driver
        # NOTE(TheJulia): For L2VNI cases, VNI-to-VLAN mappings should
        # have been cleaned up during port deletion via
        # _unplug_port_from_segment(). This deletes the VLAN itself.
        exc_info = None
        physnet_vlans_cache = {}
        for switch_name, switch in self._get_devices_by_physnet(physnet):
            physnet_vlans = None
            if switch.trunk_vlans_converge and switch.get_trunk_ports():
                switch_physnets = frozenset(switch.get_physical_networks())
                if switch_physnets not in physnet_vlans_cache:
                    physnet_vlans_cache[switch_physnets] = (
                        self._get_physnet_vlans(context._plugin_context,
                                                list(switch_physnets)))
                physnet_vlans = physnet_vlans_cache[switch_physnets]
            try:
                switch.del_network(segmentation_id, network['id'],
                                   physnet_vlans=physnet_vlans)
            except Exception as e:
                LOG.error("Failed to delete network %(net_id)s "
                          "on device: %(switch)s, reason: %(exc)s",
                          {'net_id': network['id'],
                           'switch': switch_name,
                           'exc': e})
                # Save any exceptions for later reraise.
                exc_info = sys.exc_info()
            else:
                LOG.info('Network %(net_id)s has been deleted on device '
                         '%(device)s', {'net_id': network['id'],
                                        'device': switch_name})
        if exc_info:
            raise exc_info[1]

    def create_subnet_precommit(self, context):
        """Allocate resources for a new subnet.

        :param context: SubnetContext instance describing the new
            subnet.

        rt = context.current
        device_id = port['device_id']
        device_owner = port['device_owner']
        Create a new subnet, allocating resources as necessary in the
        database. Called inside transaction context on session. Call
        cannot block.  Raising an exception will result in a rollback
        of the current transaction.
        """
        pass

    def create_subnet_postcommit(self, context):
        """Create a subnet.

        :param context: SubnetContext instance describing the new
            subnet.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Raising an exception will
        cause the deletion of the resource.
        """
        pass

    def update_subnet_precommit(self, context):
        """Update resources of a subnet.

        :param context: SubnetContext instance describing the new
            state of the subnet, as well as the original state prior
            to the update_subnet call.

        Update values of a subnet, updating the associated resources
        in the database. Called inside transaction context on session.
        Raising an exception will result in rollback of the
        transaction.

        update_subnet_precommit is called for all changes to the
        subnet state. It is up to the mechanism driver to ignore
        state or state changes that it does not know or care about.
        """
        pass

    def update_subnet_postcommit(self, context):
        """Update a subnet.

        :param context: SubnetContext instance describing the new
            state of the subnet, as well as the original state prior
            to the update_subnet call.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Raising an exception will
        cause the deletion of the resource.

        update_subnet_postcommit is called for all changes to the
        subnet state.  It is up to the mechanism driver to ignore
        state or state changes that it does not know or care about.
        """
        pass

    def delete_subnet_precommit(self, context):
        """Delete resources for a subnet.

        :param context: SubnetContext instance describing the current
            state of the subnet, prior to the call to delete it.

        Delete subnet resources previously allocated by this
        mechanism driver for a subnet. Called inside transaction
        context on session. Runtime errors are not expected, but
        raising an exception will result in rollback of the
        transaction.
        """
        pass

    def delete_subnet_postcommit(self, context):
        """Delete a subnet.

        :param context: SubnetContext instance describing the current
            state of the subnet, prior to the call to delete it.

        Called after the transaction commits. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance. Runtime errors are not
        expected, and will not prevent the resource from being
        deleted.
        """
        pass

    def create_port_precommit(self, context):
        """Allocate resources for a new port.

        :param context: PortContext instance describing the port.

        Create a new port, allocating resources as necessary in the
        database. Called inside transaction context on session. Call
        cannot block.  Raising an exception will result in a rollback
        of the current transaction.
        """
        pass

    def create_port_postcommit(self, context):
        """Create a port.

        :param context: PortContext instance describing the port.

        Called after the transaction completes. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance.  Raising an exception will
        result in the deletion of the resource.
        """
        pass

    def update_port_precommit(self, context):
        """Update resources of a port.

        :param context: PortContext instance describing the new
            state of the port, as well as the original state prior
            to the update_port call.

        Called inside transaction context on session to complete a
        port update as defined by this mechanism driver. Raising an
        exception will result in rollback of the transaction.

        update_port_precommit is called for all changes to the port
        state. It is up to the mechanism driver to ignore state or
        state changes that it does not know or care about.
        """
        pass

    def update_port_postcommit(self, context):
        """Update a port.

        :param context: PortContext instance describing the new
            state of the port, as well as the original state prior
            to the update_port call.

        Called after the transaction completes. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance.  Raising an exception will
        result in the deletion of the resource.

        update_port_postcommit is called for all changes to the port
        state. It is up to the mechanism driver to ignore state or
        state changes that it does not know or care about.

        :raises: GenericSwitchInvalidPortId if a port_id value
                 fails validation.
        """
        port = context.current

        segment = context.bottom_bound_segment
        if ngs_utils.is_port_bound(port):
            binding_profile = port['binding:profile']
            local_link_information = binding_profile.get(
                'local_link_information')
            if not local_link_information:
                return
            # The switch port is configured when the port becomes bound. A
            # port that was already bound is being updated for another
            # reason, e.g. a status change caused by "provisioning_complete"
            # or by an agent such as ovn-controller reporting the port down.
            # We don't want to configure the port a second time. A change of
            # binding inputs unbinds the port first, see the unbind case
            # below.
            if ngs_utils.is_port_bound(context.original):
                LOG.debug("Port %(port_id)s was already bound, "
                          "not doing anything",
                          {'port_id': port['id']})
                return
            # If binding has already succeeded, we should have valid links
            # at this point, but check just in case.
            if not self._is_link_valid(port, segment):
                return
            is_802_3ad = ngs_utils.is_802_3ad(binding_profile)
            for link in local_link_information:
                port_id = validation.validate_port_id(
                    link.get('port_id'))
                switch_info = link.get('switch_info')
                switch_id = link.get('switch_id')
                switch = device_utils.get_switch_device(
                    self.switches, switch_info=switch_info,
                    ngs_mac_address=switch_id)

                # NOTE(TheJulia): Defaulting to VLAN 1 when segmentation_id
                # is absent was inherited behavior and should be
                # re-evaluated to determine if it remains appropriate.
                segmentation_id = int(
                    segment.get(api.SEGMENTATION_ID) or 1)

                # L2VNI support
                self._configure_l2vni_if_needed(
                    context, switch, switch_info, segment, segmentation_id)

                LOG.debug("Putting switch port %(switch_port)s on "
                          "%(switch_info)s in vlan %(segmentation_id)s",
                          {'switch_port': port_id, 'switch_info': switch_info,
                           'segmentation_id': segmentation_id})
                trunk_details = port.get('trunk_details', {})
                plug_kwargs = {}
                if trunk_details:
                    plug_kwargs["trunk_details"] = trunk_details
                mtu = self._get_port_mtu(context, switch)
                if mtu:
                    plug_kwargs["mtu"] = mtu
                # Move port to network
                if is_802_3ad:
                    if (trunk_details and not
                            switch.support_trunk_on_bond_ports):
                        raise ngs_exc.GenericSwitchNotSupported(
                            feature="trunks",
                            switch=switch.device_name,
                            error="Trunks are not supported on bond ports.")
                    switch.plug_bond_to_network(port_id, segmentation_id,
                                                **plug_kwargs)
                else:
                    if trunk_details and not switch.support_trunk_on_ports:
                        raise ngs_exc.GenericSwitchNotSupported(
                            feature="trunks",
                            switch=switch.device_name,
                            error="Trunks are not supported on ports.")
                    switch.plug_port_to_network(port_id, segmentation_id,
                                                **plug_kwargs)
                LOG.info("Successfully plugged port %(port_id)s in segment "
                         "%(segment_id)s on device %(device)s",
                         {'port_id': port['id'], 'device': switch_info,
                          'segment_id': segmentation_id})

            provisioning_blocks.provisioning_complete(
                context._plugin_context, port['id'], resources.PORT,
                GENERIC_SWITCH_ENTITY)
            for subport in port.get('trunk_details', {}).get("sub_ports", []):
                subport_obj = context._plugin.get_port(context.plugin_context,
                                                       subport['port_id'])
                if subport_obj['status'] != const.PORT_STATUS_ACTIVE:
                    context._plugin.update_port_status(
                        context.plugin_context, subport["port_id"],
                        const.PORT_STATUS_ACTIVE)
        elif ngs_utils.is_port_bound(context.original):
            # The port has been unbound. This will cause the local link
            # information to be lost, so remove the port from the segment on
            # the switch now while we have the required information.
            self._unplug_port_from_segment(
                context, context.original,
                context.original_bottom_bound_segment,
                vxlan_segment=context.original_top_bound_segment)

    def delete_port_precommit(self, context):
        """Delete resources of a port.

        :param context: PortContext instance describing the current
            state of the port, prior to the call to delete it.

        Called inside transaction context on session. Runtime errors
        are not expected, but raising an exception will result in
        rollback of the transaction.
        """
        pass

    def delete_port_postcommit(self, context):
        """Delete a port.

        :param context: PortContext instance describing the current
            state of the port, prior to the call to delete it.

        Called after the transaction completes. Call can block, though
        will block the entire process so care should be taken to not
        drastically affect performance.  Runtime errors are not
        expected, and will not prevent the resource from being
        deleted.
        """

        port = context.current
        if ngs_utils.is_port_bound(port):
            self._unplug_port_from_segment(
                context, port, context.bottom_bound_segment,
                vxlan_segment=context.top_bound_segment)

    def bind_port(self, context):
        """Attempt to bind a port.

        :param context: PortContext instance describing the port

        This method is called outside any transaction to attempt to
        establish a port binding using this mechanism driver. Bindings
        may be created at each of multiple levels of a hierarchical
        network, and are established from the top level downward. At
        each level, the mechanism driver determines whether it can
        bind to any of the network segments in the
        context.segments_to_bind property, based on the value of the
        context.host property, any relevant port or network
        attributes, and its own knowledge of the network topology. At
        the top level, context.segments_to_bind contains the static
        segments of the port's network. At each lower level of
        binding, it contains static or dynamic segments supplied by
        the driver that bound at the level above. If the driver is
        able to complete the binding of the port to any segment in
        context.segments_to_bind, it must call context.set_binding
        with the binding details. If it can partially bind the port,
        it must call context.continue_binding with the network
        segments to be used to bind at the next lower level.

        If the binding results are committed after bind_port returns,
        they will be seen by all mechanism drivers as
        update_port_precommit and update_port_postcommit calls. But if
        some other thread or process concurrently binds or updates the
        port, these binding results will not be committed, and
        update_port_precommit and update_port_postcommit will not be
        called on the mechanism drivers with these results. Because
        binding results can be discarded rather than committed,
        drivers should avoid making persistent state changes in
        bind_port, or else must ensure that such state changes are
        eventually cleaned up.

        Implementing this method explicitly declares the mechanism
        driver as having the intention to bind ports. This is inspected
        by the QoS service to identify the available QoS rules you
        can use with ports.
        """

        # NOTE(vsaienko): Important that this method remains lightweight.
        # The actual port handling is done in update_port_postcommit.
        # For more info please read docstring.

        port = context.current
        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        if ngs_utils.is_port_supported(port) and local_link_information:
            # Filter segments where port is already assigned to subnet(s)
            subnets = []
            for fixed_ip in port.get('fixed_ips', []):
                subnet_id = fixed_ip.get('subnet_id')
                if subnet_id:
                    subnets.append(context._plugin.get_subnet(
                        context.plugin_context,
                        subnet_id))
            segments = []
            if len(subnets) > 0:
                for segment in context.segments_to_bind:
                    for subnet in subnets:
                        segment_id = subnet.get('segment_id')
                        if segment_id is None or segment_id == segment[api.ID]:
                            segments.append(segment)
            else:
                segments = context.segments_to_bind

            # NOTE(jamesdenton): If any link of the port is invalid, none
            # of the links should be processed.
            if not self._is_link_valid(port, segments[0]):
                return

            # NOTE(TheJulia): Pre-flight the per-port VLAN limit so an
            # excessive request is rejected before the port binds and
            # before any configuration is pushed to the switch. Without
            # this, a large trunk request can exhaust the switch ASIC's
            # per-port VLAN capacity, after which further configuration
            # silently fails to apply. See bug #2169302.
            try:
                self._check_port_vlan_limits(port, segments[0])
            except ngs_exc.GenericSwitchVlanLimitExceeded as e:
                LOG.error("Rejecting binding for port %(port_id)s: %(exc)s",
                          {'port_id': port['id'], 'exc': e})
                raise n_exc.PortBindingError(port_id=port['id'],
                                             host=context.host)

            context.set_binding(segments[0][api.ID],
                                portbindings.VIF_TYPE_OTHER, {})

            provisioning_blocks.add_provisioning_component(
                context._plugin_context, port['id'], resources.PORT,
                GENERIC_SWITCH_ENTITY)

    def _is_link_valid(self, port, segment):
        """Return whether a link references valid switch and segment.

        If the local link information refers to a switch that is not
        known to NGS or the switch is not associated with the respective
        physnet, the port will not be processed and no exception will
        be raised.

        :param port: The port to check
        :param segment: The segment to check against
        :returns: Whether the link refers to a configured switch and/or switch
                  is associated with physnet
        :raises: GenericSwitchInvalidPortId if a port_id value
                 fails validation.
        """

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        for link in local_link_information:
            port_id = validation.validate_port_id(
                link.get('port_id'))
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)
            if not switch:
                LOG.error("Cannot bind port %(port)s as device %(device)s "
                          "is not configured. Check baremetal port link "
                          "configuration.",
                          {'port': port['id'],
                           'device': switch_info})
                return False

            physnet = segment.get(api.PHYSICAL_NETWORK)
            switch_physnets = switch.get_physical_networks()
            # NOTE(TheJulia): Defaulting to VLAN 1 when segmentation_id
            # is absent was inherited behavior and should be
            # re-evaluated to determine if it remains appropriate.
            segmentation_id = int(
                segment.get(api.SEGMENTATION_ID) or 1)

            if switch_physnets and physnet not in switch_physnets:
                LOG.error("Cannot bind port %(port)s as device %(device)s "
                          "is not on physical network %(physnet)s. Check "
                          "baremetal port link configuration.",
                          {'port': port['id'], 'device': switch_info,
                           'physnet': physnet})
                return False

            # Fail if port or vlan not in allow list
            if not switch.is_allowed(port_id, segmentation_id):
                LOG.warning("Skipped binding port %(port_id)s, "
                            "port %(port)s in segment "
                            "%(segment_id)s on device %(device)s, as either "
                            "the port or vlan is not on the allow list",
                            {'port_id': port['id'], 'port': port_id,
                             'device': switch_info,
                             'segment_id': segmentation_id})
                return False
        return True

    def _check_links_vlan_limit(self, local_link_information, count):
        """Raise if count exceeds any link's per-port VLAN limit.

        :param local_link_information: Local link information of the
            port being checked.
        :param count: Number of VLANs which would be on the port.
        :raises: GenericSwitchVlanLimitExceeded when the count would
                 exceed a device's per-port VLAN limit.
        """
        for link in local_link_information:
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)
            if not switch:
                # Unknown switches are handled by _is_link_valid.
                continue
            max_vlans = switch.get_max_vlans_per_port()
            if max_vlans is None:
                continue
            if count > max_vlans:
                raise ngs_exc.GenericSwitchVlanLimitExceeded(
                    switch=switch.device_name,
                    port=link.get('port_id'),
                    count=count,
                    limit=max_vlans)

    def _check_port_vlan_limits(self, port, segment):
        """Check a binding against device per-port VLAN limits.

        Counts the VLANs which the binding would place on the switch
        port: the native VLAN of the segment plus one VLAN per trunk
        subport. This is a pre-flight check only and does not interact
        with the switch.

        :param port: The port being bound.
        :param segment: The segment the port is binding to.
        :raises: GenericSwitchVlanLimitExceeded when the VLANs placed on
                 a port would exceed the device's limit.
        """
        vlans = {segment.get(api.SEGMENTATION_ID) or 1}
        for sub_port in port.get('trunk_details', {}).get('sub_ports', []):
            vlans.add(sub_port['segmentation_id'])

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')
        self._check_links_vlan_limit(local_link_information, len(vlans))

    def _check_subport_vlan_limits(self, port, subports):
        """Check subport additions against per-port VLAN limits.

        Counts the VLANs which will be on the port after the addition:
        every subport of the trunk (trunk_details reflects the trunk
        state after the addition and falls back to the subports being
        added) plus the native VLAN of the trunk parent.

        :param port: Parent port dictionary.
        :param subports: List of subports being added.
        :raises: GenericSwitchVlanLimitExceeded when the resulting VLAN
                 count would exceed the device's limit.
        """
        trunk_details = port.get('trunk_details') or {}
        resulting_subports = trunk_details.get('sub_ports')
        if resulting_subports is None:
            resulting_subports = subports
        seg_ids = {sub_port['segmentation_id']
                   for sub_port in resulting_subports}
        # The native VLAN of the trunk parent also occupies the port.
        count = len(seg_ids) + 1

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')
        self._check_links_vlan_limit(local_link_information, count)

    def _check_trunk_port_vlan_limits(self, switch, switch_name,
                                      segmentation_id, physnet_vlans=None):
        """Check uplink trunk ports against per-port VLAN limits.

        Merge-mode drivers add one VLAN at a time and Neutron cannot
        know which VLANs are already present on their uplink trunk
        ports, so the running state of the device is queried before a
        new VLAN is pushed to it.

        Converge drivers (trunk_vlans_converge) rewrite the complete
        permitted set of every uplink trunk port (ngs_trunk_ports)
        from the VLANs known to Neutron in the same operation, so
        physnet_vlans is counted directly and the switch is never
        queried.

        See bug #2169302.

        :param switch: The switch device the network is being added to.
        :param switch_name: Name of the switch, for logging.
        :param segmentation_id: VLAN ID of the network being created.
        :param physnet_vlans: Complete set of VLAN IDs on the physical
            network, or None when the switch is merge-mode.
        :raises: GenericSwitchVlanLimitExceeded when adding the VLAN
                 would exceed a trunk port's per-port VLAN limit.
        """
        max_vlans = switch.get_max_vlans_per_port()
        if max_vlans is None:
            return
        trunk_ports = switch.get_trunk_ports()
        if not trunk_ports:
            return

        if switch.trunk_vlans_converge:
            # The same operation rewrites the complete trunk VLAN list
            # of every trunk port from physnet_vlans. So the set is the
            # per-port VLAN count the write produces.
            if len(physnet_vlans) > max_vlans:
                raise ngs_exc.GenericSwitchVlanLimitExceeded(
                    switch=switch_name,
                    port=trunk_ports[0],
                    count=len(physnet_vlans),
                    limit=max_vlans)
            return

        for port_id in trunk_ports:
            vlans = switch.get_port_vlans(port_id)
            if vlans is None:
                LOG.warning("Switch %(switch)s has a per-port VLAN "
                            "limit of %(limit)s configured but its "
                            "driver does not support querying VLANs "
                            "on trunk port %(port)s; the limit cannot "
                            "be enforced on this port.",
                            {'switch': switch_name,
                             'limit': max_vlans,
                             'port': port_id})
                continue
            if segmentation_id in vlans:
                # Already present on the port; the request would not
                # change the port configuration.
                continue
            if len(vlans) + 1 > max_vlans:
                raise ngs_exc.GenericSwitchVlanLimitExceeded(
                    switch=switch_name,
                    port=port_id,
                    count=len(vlans) + 1,
                    limit=max_vlans)

    def _get_port_mtu(self, context, switch):
        """Return the MTU to set on a port, or None.

        Returns None when MTU management is disabled or no MTU is
        available from the network or switch config.
        """
        if not switch._manage_mtu():
            return None
        network = context.network.current
        mtu = None
        if isinstance(network, dict):
            mtu = network.get('mtu')
        if not mtu:
            mtu = switch._get_port_default_mtu()
        if not mtu:
            return None
        trunk_mtu = switch._get_trunk_port_mtu()
        if trunk_mtu and mtu > trunk_mtu:
            raise ngs_exc.GenericSwitchMtuExceedError(
                mtu=mtu,
                trunk_mtu=trunk_mtu,
                switch=switch.device_name)
        return mtu

    def _configure_l2vni_if_needed(self, context, switch, switch_info,
                                   segment, segmentation_id):
        """Configure L2VNI mapping if this is a VXLAN over VLAN scenario.

        In hierarchical port binding with VXLAN, Neutron creates:
        - Top segment: VXLAN network with VNI
        - Bottom segment: Dynamically allocated local VLAN per switch

        This method maps the local VLAN to the global VNI, enabling VXLAN
        overlay traffic. The mapping is only created once (idempotent) even
        when multiple ports bind to the same network.

        Workflow:
        1. Check if top=VXLAN and bottom=VLAN (L2VNI scenario)
        2. Validate VNI and VLAN IDs are present
        3. Check switch capability (PLUG_SWITCH_TO_NETWORK defined)
        4. Query if VNI already configured (idempotency)
        5. Configure VNI-to-VLAN mapping if needed

        :param context: PortContext with top/bottom bound segments
        :param switch: Switch device object
        :param switch_info: Switch identifier for logging
        :param segment: Bottom bound segment (VLAN)
        :param segmentation_id: VLAN ID
        :raises: GenericSwitchConfigException if VNI or VLAN ID missing
        """
        vxlan_seg = context.top_bound_segment
        vxlan_type = vxlan_seg.get(api.NETWORK_TYPE)
        vlan_type = segment.get(api.NETWORK_TYPE)

        if ((vxlan_type in [const.TYPE_VXLAN, const.TYPE_GENEVE])
                and vlan_type == const.TYPE_VLAN):
            # NOTE(TheJulia): In this case, we have a VXLAN network on
            # the top bound segment, and for the actual attachment we
            # will wire the segment to an intermediary vlan as well.
            vni = vxlan_seg.get(api.SEGMENTATION_ID)
            if not vni:
                msg = ("Unable to bind L2VNI without vni set on "
                       "the vxlan segment")
                raise ngs_exc.GenericSwitchConfigException(msg)
            if not segment.get(api.SEGMENTATION_ID):
                msg = ("Unable to bind L2VNI without vlan set on "
                       "the vlan segment")
                raise ngs_exc.GenericSwitchConfigException(msg)

            # Check if switch supports L2VNI configuration
            if not switch.PLUG_SWITCH_TO_NETWORK:
                LOG.warning("Switch %(switch)s does not support L2VNI "
                            "(PLUG_SWITCH_TO_NETWORK not defined). "
                            "VNI %(vni)s will not be configured on "
                            "VLAN %(vlan)s.",
                            {'switch': switch_info, 'vni': vni,
                             'vlan': segmentation_id})
            else:
                # Check if VNI is already configured on this VLAN
                # (idempotency check)
                if not switch.vlan_has_vni(segmentation_id, vni):
                    # Extract physnet for per-physnet mcast-group resolution
                    physnet = segment.get(api.PHYSICAL_NETWORK)
                    LOG.debug("Putting fabric vni %(vni)s on vlan "
                              "%(segmentation_id)s on "
                              "%(switch_info)s (physnet: %(physnet)s)",
                              {'vni': vni,
                               'segmentation_id': segmentation_id,
                               'switch_info': switch_info,
                               'physnet': physnet})
                    switch.plug_switch_to_network(vni, segmentation_id,
                                                  physnet=physnet)
                else:
                    LOG.debug("VNI %(vni)s already configured on vlan "
                              "%(segmentation_id)s on "
                              "%(switch_info)s, skipping",
                              {'vni': vni,
                               'segmentation_id': segmentation_id,
                               'switch_info': switch_info})

    def _get_subport_l2vni_info(self, subport_obj, segmentation_id):
        """Extract and validate VNI and segment info from subport.

        :param subport_obj: Full subport object (from core_plugin.get_port)
        :param segmentation_id: VLAN ID from trunk subport relationship
        :returns: Tuple of (vni, segmentation_id, physnet, segment_id) or
                  (None, None, None, None) if validation fails
        """
        binding_profile = subport_obj.get('binding:profile', {})
        vni = binding_profile.get('vni')

        if not vni:
            return None, None, None, None

        if not segmentation_id:
            LOG.warning("Subport %(port_id)s has VNI %(vni)s but no "
                        "segmentation_id, skipping L2VNI processing",
                        {'port_id': subport_obj.get('id'), 'vni': vni})
            return None, None, None, None

        physnet = binding_profile.get('physical_network')
        segment_id = binding_profile.get('segment_id')
        return vni, segmentation_id, physnet, segment_id

    def _configure_l2vni_for_subport(self, subport_obj, segmentation_id,
                                     switch, switch_info):
        """Configure L2VNI mapping for a subport if VNI is present.

        For subports with VNI in their binding_profile, configures the
        VNI-to-VLAN mapping on the switch.

        :param subport_obj: Full subport object (from core_plugin.get_port)
        :param segmentation_id: VLAN ID from trunk subport relationship
        :param switch: Switch device object
        :param switch_info: Switch identifier for logging
        """
        (vni,
         segmentation_id,
         physnet,
         _) = self._get_subport_l2vni_info(subport_obj, segmentation_id)

        if not vni:
            return

        # Check if switch supports L2VNI configuration
        if not switch.PLUG_SWITCH_TO_NETWORK:
            LOG.warning("Switch %(switch)s does not support L2VNI "
                        "(PLUG_SWITCH_TO_NETWORK not defined). VNI %(vni)s "
                        "will not be configured on VLAN %(vlan)s for subport "
                        "%(port_id)s.",
                        {'switch': switch_info, 'vni': vni,
                         'vlan': segmentation_id,
                         'port_id': subport_obj.get('id')})
            return

        # Check if VNI is already configured on this VLAN (idempotency check)
        if switch.vlan_has_vni(segmentation_id, vni):
            LOG.debug("VNI %(vni)s already configured on VLAN %(vlan)s on "
                      "%(switch_info)s for subport %(port_id)s, skipping",
                      {'vni': vni, 'vlan': segmentation_id,
                       'switch_info': switch_info,
                       'port_id': subport_obj.get('id')})
            return

        LOG.debug("Configuring VNI %(vni)s on VLAN %(vlan)s on "
                  "%(switch_info)s for subport %(port_id)s "
                  "(physnet: %(physnet)s)",
                  {'vni': vni, 'vlan': segmentation_id,
                   'switch_info': switch_info,
                   'port_id': subport_obj.get('id'),
                   'physnet': physnet})
        switch.plug_switch_to_network(vni, segmentation_id,
                                      physnet=physnet)

    def _cleanup_l2vni_for_subport(self, context, subport_obj, segmentation_id,
                                   switch, switch_info):
        """Clean up L2VNI mapping for a subport if VNI is present.

        For subports with VNI in their binding_profile, checks if the VLAN
        segment still exists in Neutron and if the VLAN has ports, then
        removes the VNI-to-VLAN mapping if appropriate.

        If the subport's binding_profile contains a segment_id, it will be
        used to query the segment directly. Otherwise, falls back to
        port-based checking only.

        :param context: Request context
        :param subport_obj: Full subport object (from core_plugin.get_port)
        :param segmentation_id: VLAN ID from trunk subport relationship
        :param switch: Switch device object
        :param switch_info: Switch identifier for logging
        """
        (vni,
         segmentation_id,
         physnet,
         segment_id) = self._get_subport_l2vni_info(
            subport_obj, segmentation_id)

        if not vni:
            return

        self._remove_l2vni_mapping(
            context, None, switch, switch_info, segmentation_id, vni,
            physnet, segment_id=segment_id)

    def _check_segment_exists_by_id(self, context, segment_id):
        """Check if a segment exists by direct UUID lookup.

        :param context: Request context
        :param segment_id: Neutron segment UUID
        :returns: True if segment exists, False if deleted
        """
        segment = network_obj.NetworkSegment.get_object(
            context, id=segment_id)
        return segment is not None

    def _check_segment_exists_by_network(self, context, network_id,
                                         segmentation_id, physnet):
        """Check if a VLAN segment exists by querying network segments.

        :param context: Request context
        :param network_id: Neutron network UUID
        :param segmentation_id: VLAN ID to match
        :param physnet: Physical network to match
        :returns: True if segment exists, False if deleted
        """
        segments = segments_db.get_network_segments(
            context, network_id, filter_dynamic=None)

        # Check if VLAN segment with matching segmentation_id and
        # physnet still exists
        return any(
            seg['network_type'] == const.TYPE_VLAN
            and seg['segmentation_id'] == segmentation_id
            and seg.get('physical_network') == physnet
            for seg in segments
        )

    def _check_segment_exists(self, context, segment_id, network_id,
                              segmentation_id, physnet):
        """Check if a VLAN segment exists in Neutron.

        Tries segment_id lookup first (most efficient), falls back to
        network_id lookup if needed.

        :param context: Request context
        :param segment_id: Neutron segment UUID (preferred, optional)
        :param network_id: Neutron network UUID (fallback, optional)
        :param segmentation_id: VLAN ID
        :param physnet: Physical network
        :returns: True if segment exists, False if deleted, None if check
                  skipped (no segment_id or network_id provided)
        """
        if segment_id:
            return self._check_segment_exists_by_id(context, segment_id)
        elif network_id:
            return self._check_segment_exists_by_network(
                context, network_id, segmentation_id, physnet)
        return None

    def _remove_l2vni_mapping(self, context, network_id, switch, switch_info,
                              segmentation_id, vni, physnet, segment_id=None):
        """Remove VNI-to-VLAN mapping using hybrid segment + port checking.

        Uses a two-phase approach when network_id or segment_id is provided:
        1. Check if VLAN segment exists in Neutron
           - If segment_id provided: Query the specific segment directly
           - If network_id provided: Query all segments for the network
           - If deleted: Remove L2VNI mapping unconditionally (Neutron is
             authoritative)
        2. If segment exists (or no segment info provided): Check if this
           switch has ports using the VLAN
           - If no ports: Remove L2VNI mapping from this switch (per-switch
             optimization)
           - If ports exist: Keep mapping (other ports still using it)

        This hybrid approach enables:
        - Authoritative cleanup when networking-baremetal removes segments
        - Static trunk support (segment deleted = cleanup regardless of ports)
        - Multi-switch optimization (each switch cleans up VLANs it's not
          using)

        :param context: Request context
        :param network_id: Neutron network UUID (None to skip network query)
        :param switch: Switch device object
        :param switch_info: Switch identifier for logging
        :param segmentation_id: VLAN ID
        :param vni: VNI to remove
        :param physnet: Physical network (optional)
        :param segment_id: Specific segment UUID (preferred over network_id)
        """
        if not switch.PLUG_SWITCH_TO_NETWORK:
            return

        # Phase 1: Check if segment exists in Neutron (authoritative check)
        segment_exists = self._check_segment_exists(
            context, segment_id, network_id, segmentation_id, physnet)

        if segment_exists is False:
            # Segment deleted - remove L2VNI unconditionally
            LOG.debug("Segment for VLAN %(vlan)s no longer exists in Neutron. "
                      "Removing VNI %(vni)s from %(switch_info)s.",
                      {'vlan': segmentation_id, 'vni': vni,
                       'switch_info': switch_info})
            self._unplug_switch_from_network(
                switch, switch_info, vni, segmentation_id, physnet)
            return

        # Phase 2: Segment exists (or check skipped) - check if this switch
        # has ports using it
        if switch.vlan_has_ports(segmentation_id):
            LOG.debug("VLAN %(vlan)s still has ports on %(switch_info)s, "
                      "keeping VNI %(vni)s mapping",
                      {'vlan': segmentation_id, 'switch_info': switch_info,
                       'vni': vni})
            return

        # Segment exists (or check skipped) but no ports on this switch -
        # remove L2VNI
        LOG.debug("Removing VNI %(vni)s from VLAN %(vlan)s on %(switch_info)s "
                  "as no ports remain on this switch (physnet: %(physnet)s)",
                  {'vni': vni, 'vlan': segmentation_id,
                   'switch_info': switch_info, 'physnet': physnet})
        self._unplug_switch_from_network(
            switch, switch_info, vni, segmentation_id, physnet)

    def _unplug_switch_from_network(self, switch, switch_info, vni,
                                    segmentation_id, physnet):
        """Execute switch command to remove VNI-to-VLAN mapping.

        Extracted helper method to centralize error handling for
        unplug_switch_from_network calls.

        :param switch: Switch device object
        :param switch_info: Switch identifier for logging
        :param vni: VNI to remove
        :param segmentation_id: VLAN ID
        :param physnet: Physical network (optional)
        """
        try:
            switch.unplug_switch_from_network(vni, segmentation_id,
                                              physnet=physnet)
        except ngs_exc.GenericSwitchNetmikoConnectError:
            LOG.error("Failed to remove VNI %(vni)s from VLAN %(vlan)s on "
                      "%(switch)s due to connectivity issue. Verify switch is "
                      "reachable and credentials are correct. VNI-to-VLAN "
                      "mapping may remain on switch.",
                      {'vni': vni, 'vlan': segmentation_id,
                       'switch': switch_info})
        except ngs_exc.GenericSwitchNetmikoConfigError:
            LOG.error("Failed to remove VNI %(vni)s from VLAN %(vlan)s on "
                      "%(switch)s due to configuration error. Verify VLAN "
                      "%(vlan)s and VNI %(vni)s exist on switch. VNI-to-VLAN "
                      "mapping may remain on switch.",
                      {'vni': vni, 'vlan': segmentation_id,
                       'switch': switch_info})
        except ngs_exc.GenericSwitchException as e:
            LOG.error("Failed to remove VNI %(vni)s from VLAN %(vlan)s on "
                      "%(switch)s: %(exc)s. VNI-to-VLAN mapping may remain on "
                      "switch.",
                      {'vni': vni, 'vlan': segmentation_id,
                       'switch': switch_info, 'exc': e})

    def configure_l2vni_for_subport(self, context, port, subport):
        """Configure L2VNI mapping for a trunk subport.

        Extracts VNI from subport's binding profile and configures VLAN-to-VNI
        mapping on switches if VNI is present.

        :param context: Request context
        :param port: Parent port dictionary with local_link_information
        :param subport: Subport dictionary with port_id and segmentation_id
        """
        core_plugin = directory.get_plugin()
        subport_obj = core_plugin.get_port(context, subport['port_id'])
        segmentation_id = int(subport['segmentation_id'])

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        if not local_link_information:
            return

        for link in local_link_information:
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)

            self._configure_l2vni_for_subport(
                subport_obj, segmentation_id, switch, switch_info)

    def cleanup_l2vni_for_subport(self, context, port, subport):
        """Clean up L2VNI mapping for a trunk subport.

        Extracts VNI from subport's binding profile and removes VLAN-to-VNI
        mapping if the VLAN no longer has any ports.

        :param context: Request context
        :param port: Parent port dictionary with local_link_information
        :param subport: Subport dictionary with port_id and segmentation_id
        """
        core_plugin = directory.get_plugin()
        subport_obj = core_plugin.get_port(context, subport['port_id'])
        segmentation_id = int(subport['segmentation_id'])

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        if not local_link_information:
            return

        for link in local_link_information:
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)

            try:
                self._cleanup_l2vni_for_subport(
                    context, subport_obj, segmentation_id, switch, switch_info)
            except Exception as e:
                LOG.error("Failed to cleanup L2VNI for subport "
                          "%(port_id)s on switch %(switch)s: %(error)s",
                          {'port_id': subport_obj.get('id'),
                           'switch': switch_info,
                           'error': e})

    def _cleanup_l2vni_if_needed(self, context, vxlan_segment, segment, switch,
                                 segmentation_id, switch_info):
        """Clean up L2VNI mapping using hybrid segment + port checking.

        For VXLAN over VLAN (L2VNI) scenarios, uses hybrid approach to
        determine if VNI-to-VLAN mapping should be removed. See
        _remove_l2vni_mapping for details on the hybrid logic.

        :param context: Request context
        :param vxlan_segment: Top-level VXLAN segment (or None)
        :param segment: Bottom-level VLAN segment
        :param switch: Switch device object
        :param segmentation_id: VLAN ID
        :param switch_info: Switch identifier for logging
        """
        if not vxlan_segment:
            return

        vxlan_type = vxlan_segment.get(api.NETWORK_TYPE)
        vlan_type = segment.get(api.NETWORK_TYPE)
        if ((vxlan_type in [const.TYPE_VXLAN, const.TYPE_GENEVE])
                and vlan_type == const.TYPE_VLAN):
            vni = vxlan_segment.get(api.SEGMENTATION_ID)
            if vni and segmentation_id:
                physnet = segment.get(api.PHYSICAL_NETWORK)
                network_id = segment.get(api.NETWORK_ID)
                self._remove_l2vni_mapping(
                    context, network_id, switch, switch_info,
                    segmentation_id, vni, physnet)

    def _unplug_port_from_segment(self, context, port, segment,
                                  vxlan_segment=None):
        """Unplug a port from a segment with L2VNI cleanup if applicable.

        Removes the port from the VLAN on the switch. For L2VNI scenarios
        (VXLAN over VLAN), uses hybrid segment + port checking to determine
        if VNI-to-VLAN mapping should be removed.

        L2VNI Cleanup Logic (Hybrid Approach):
        1. Port is unplugged from VLAN
        2. If vxlan_segment provided and is VXLAN type:
           a. Check if VLAN segment exists in Neutron
              - If deleted: Remove VNI mapping unconditionally
           b. If segment exists: Check if this switch has ports using VLAN
              - If no ports: Remove VNI mapping from this switch
              - If ports exist: Keep VNI mapping

        This hybrid approach enables authoritative cleanup when segments are
        deleted, static trunk support, and per-switch resource optimization.

        If the configuration required to unplug the port is not present
        (e.g. local link information), the port will not be unplugged and no
        exception will be raised.

        :param context: Request context
        :param port: The port to unplug
        :param segment: The segment from which to unplug the port (VLAN)
        :param vxlan_segment: Optional top-level VXLAN segment for L2VNI
                              cleanup. If provided and is VXLAN type, cleanup
                              logic will remove VNI mapping when appropriate.
        :raises: GenericSwitchInvalidPortId if a port_id value
                 fails validation.
        """
        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')
        if not local_link_information:
            return

        is_802_3ad = ngs_utils.is_802_3ad(binding_profile)
        for link in local_link_information:
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)
            if not switch:
                continue
            port_id = validation.validate_port_id(
                link.get('port_id'))
            # NOTE(TheJulia): Defaulting to VLAN 1 when segmentation_id
            # is absent was inherited behavior and should be
            # re-evaluated to determine if it remains appropriate.
            segmentation_id = int(
                segment.get(api.SEGMENTATION_ID) or 1)
            LOG.debug("Unplugging port %(port)s on %(switch_info)s from vlan: "
                      "%(segmentation_id)s",
                      {'port': port_id, 'switch_info': switch_info,
                       'segmentation_id': segmentation_id})
            try:
                if is_802_3ad:
                    switch.unplug_bond_from_network(port_id, segmentation_id)
                else:
                    switch.delete_port(port_id, segmentation_id)
            except Exception as e:
                LOG.error("Failed to unplug port %(port_id)s "
                          "on device: %(switch)s from network %(net_id)s "
                          "reason: %(exc)s",
                          {'port_id': port['id'],
                           'net_id': segment['network_id'],
                           'switch': switch_info, 'exc': e})
                raise e
            LOG.info('Port %(port_id)s has been unplugged from network '
                     '%(net_id)s on device %(device)s',
                     {'port_id': port['id'], 'net_id': segment['network_id'],
                      'device': switch_info})

            # Check if we need to unplug VNI for L2VNI case
            self._cleanup_l2vni_if_needed(
                context.plugin_context, vxlan_segment, segment, switch,
                segmentation_id, switch_info)

    def _get_physnet_vlans(self, plugin_context, physnets):
        """Query all VLAN segmentation IDs across the given physnets.

        :param plugin_context: Neutron admin context for DB access.
        :param physnets: List of physical network names, or empty list
            for all physnets (no-physnet-configured case).
        :returns: Set of segmentation IDs.
        """
        kwargs = {}
        if physnets:
            kwargs['physical_network'] = physnets

        segments = network_obj.NetworkSegment.get_objects(
            plugin_context, network_type='vlan', **kwargs)

        return {s.segmentation_id for s in segments}

    def _get_devices_by_physnet(self, physnet):
        """Generator yielding switches on a particular physical network.

        :param physnet: Physical network to filter by.
        :returns: Yields 2-tuples containing the name of the switch and the
            switch device object.
        """
        for switch_name, switch in self.switches.items():
            physnets = switch.get_physical_networks()
            # NOTE(mgoddard): If the switch has no physical networks then
            # follow the old behaviour of mapping all networks to it.
            if not physnets or physnet in physnets:
                yield switch_name, switch

    def subports_added(self, context, port, subports):
        """Tell the agent about new subports to add.

        :param context: Request context
        :param port: Port dictionary
        :subports: List with subports
        :raises: GenericSwitchInvalidPortId if a port_id value
                 fails validation.
        """

        # set the correct state on port in the case where it has subports.
        # If the parent port has been deleted then that delete will handle
        # removing the trunked vlans on the switch using the mac
        if not port:
            LOG.debug('Discarding attempt to ensure subports on a port'
                      'that has been deleted')
            return

        if not ngs_utils.is_port_supported(port):
            return

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        if not local_link_information:
            return

        # Check the resulting trunk against the per-port VLAN limits
        # before applying it, so an excessive request is rejected rather
        # than exhausting the switch ASIC's capacity. See bug #2169302.
        self._check_subport_vlan_limits(port, subports)

        for link in local_link_information:
            port_id = validation.validate_port_id(
                link.get('port_id'))
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)

            switch.add_subports_on_trunk(
                binding_profile, port_id, subports,
                trunk_details=port.get('trunk_details'))

        core_plugin = directory.get_plugin()

        for subport in subports:
            self.configure_l2vni_for_subport(context, port, subport)

            subport_obj = core_plugin.get_port(context,
                                               subport['port_id'])
            if subport_obj['status'] != const.PORT_STATUS_ACTIVE:
                core_plugin.update_port_status(
                    context, subport["port_id"],
                    const.PORT_STATUS_ACTIVE)

    def subports_deleted(self, context, port, subports):
        """Tell the agent about subports to delete.

        :param context: Request context
        :param port: Port dictionary
        :subports: List with subports
        :raises: GenericSwitchInvalidPortId if a port_id value
                 fails validation.
        """

        if not port:
            LOG.debug('Discarding attempt to ensure subports on a port'
                      'that has been deleted')
            return

        if not ngs_utils.is_port_supported(port):
            return

        binding_profile = port['binding:profile']
        local_link_information = binding_profile.get('local_link_information')

        if not local_link_information:
            return

        for link in local_link_information:
            port_id = validation.validate_port_id(
                link.get('port_id'))
            switch_info = link.get('switch_info')
            switch_id = link.get('switch_id')
            switch = device_utils.get_switch_device(
                self.switches, switch_info=switch_info,
                ngs_mac_address=switch_id)

            switch.del_subports_on_trunk(
                binding_profile, port_id, subports,
                trunk_details=port.get('trunk_details'))

        for subport in subports:
            self.cleanup_l2vni_for_subport(context, port, subport)
