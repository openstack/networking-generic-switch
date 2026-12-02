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

from unittest import mock

import netmiko
import netmiko.base_connection
from oslo_utils import uuidutils

from networking_generic_switch.devices.netmiko_devices import arista
from networking_generic_switch import exceptions as exc
from networking_generic_switch.tests.unit.netmiko import test_netmiko_base


class TestNetmikoAristaEos(test_netmiko_base.NetmikoSwitchTestBase):

    def _make_switch_device(self):
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        return arista.AristaEos(device_cfg)

    def test_constants(self):
        self.assertIsNone(self.switch.SAVE_CONFIGURATION)

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_add_network(self, m_exec):
        self.switch.add_network(33, '0ae071f5-5be9-43e4-80ea-e41fefe85b21')
        m_exec.assert_called_with(
            self.switch,
            ['vlan 33', 'name 0ae071f55be943e480eae41fefe85b21'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_del_network(self, mock_exec):
        self.switch.del_network(33, '0ae071f5-5be9-43e4-80ea-e41fefe85b21')
        mock_exec.assert_called_with(self.switch, ['no vlan 33'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_port_to_network(self, mock_exec):
        self.switch.plug_port_to_network(3333, 33)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 3333', 'switchport mode access',
             'switchport access vlan 33'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_delete_port(self, mock_exec):
        self.switch.delete_port(3333, 33)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 3333', 'no switchport access vlan 33',
             'no switchport mode trunk',
             'switchport trunk allowed vlan none'])

    def test__format_commands(self):
        cmd_set = self.switch._format_commands(
            arista.AristaEos.ADD_NETWORK,
            segmentation_id=22,
            network_id=22,
            network_name='vlan-22')
        self.assertEqual(cmd_set, ['vlan 22', 'name vlan-22'])

        cmd_set = self.switch._format_commands(
            arista.AristaEos.DELETE_NETWORK,
            segmentation_id=22)
        self.assertEqual(cmd_set, ['no vlan 22'])

        cmd_set = self.switch._format_commands(
            arista.AristaEos.PLUG_PORT_TO_NETWORK,
            port=3333,
            segmentation_id=33)
        plug_exp = ['interface 3333', 'switchport mode access',
                    'switchport access vlan 33']
        self.assertEqual(plug_exp, cmd_set)

        cmd_set = self.switch._format_commands(
            arista.AristaEos.DELETE_PORT,
            port=3333,
            segmentation_id=33)
        del_exp = ['interface 3333', 'no switchport access vlan 33',
                   'no switchport mode trunk',
                   'switchport trunk allowed vlan none']
        self.assertEqual(del_exp, cmd_set)

        cmd_set = self.switch._format_commands(
            arista.AristaEos.ENABLE_PORT,
            port=3333)
        enable_exp = ['interface 3333', 'no shutdown']
        self.assertEqual(enable_exp, cmd_set)

        cmd_set = self.switch._format_commands(
            arista.AristaEos.DISABLE_PORT,
            port=3333)
        disable_exp = ['interface 3333', 'shutdown']
        self.assertEqual(disable_exp, cmd_set)

        cmd_set = self.switch._format_commands(
            arista.AristaEos.SET_PORT_STP_EDGE,
            port=3333)
        self.assertEqual(cmd_set,
                         ['interface 3333',
                          'spanning-tree portfast'])

        cmd_set = self.switch._format_commands(
            arista.AristaEos.UNSET_PORT_STP_EDGE,
            port=3333)
        self.assertEqual(cmd_set,
                         ['interface 3333',
                          'no spanning-tree portfast'])

        cmd_set = self.switch._format_commands(
            arista.AristaEos.SET_PORT_BPDU_GUARD,
            port=3333)
        self.assertEqual(cmd_set,
                         ['interface 3333',
                          'spanning-tree bpduguard enable'])

        cmd_set = self.switch._format_commands(
            arista.AristaEos.UNSET_PORT_BPDU_GUARD,
            port=3333)
        self.assertEqual(cmd_set,
                         ['interface 3333',
                          'no spanning-tree bpduguard'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_port_to_network_subports(self, mock_exec):
        trunk_details = {"sub_ports": [{"segmentation_id": "tag1"},
                                       {"segmentation_id": "tag2"}]}
        self.switch.plug_port_to_network(4444, 44, trunk_details=trunk_details)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 4444',
             'switchport mode trunk',
             'switchport trunk native vlan 44',
             'switchport trunk allowed vlan add 44',
             'interface 4444',
             'switchport trunk allowed vlan add tag1',
             'interface 4444',
             'switchport trunk allowed vlan add tag2'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_delete_port_subports(self, mock_exec):
        trunk_details = {"sub_ports": [{"segmentation_id": "tag1"},
                                       {"segmentation_id": "tag2"}]}
        self.switch.delete_port(4444, 44, trunk_details=trunk_details)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 4444',
             'no switchport access vlan 44',
             'no switchport mode trunk',
             'switchport trunk allowed vlan none',
             'interface 4444',
             'no switchport trunk native vlan 44',
             'switchport trunk allowed vlan remove 44',
             'interface 4444',
             'switchport trunk allowed vlan remove tag1',
             'interface 4444',
             'switchport trunk allowed vlan remove tag2'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_bond_to_network_subports(self, mock_exec):
        trunk_details = {"sub_ports": [{"segmentation_id": "tag1"},
                                       {"segmentation_id": "tag2"}]}
        self.switch.plug_bond_to_network(4444, 44, trunk_details=trunk_details)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 4444',
             'switchport mode trunk',
             'switchport trunk native vlan 44',
             'switchport trunk allowed vlan add 44',
             'interface 4444',
             'switchport trunk allowed vlan add tag1',
             'interface 4444',
             'switchport trunk allowed vlan add tag2'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_unplug_bond_from_network_subports(self, mock_exec):
        trunk_details = {"sub_ports": [{"segmentation_id": "tag1"},
                                       {"segmentation_id": "tag2"}]}
        self.switch.unplug_bond_from_network(
            4444, 44, trunk_details=trunk_details)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 4444',
             'no switchport access vlan 44',
             'no switchport mode trunk',
             'switchport trunk allowed vlan none',
             'interface 4444',
             'no switchport trunk native vlan 44',
             'switchport trunk allowed vlan remove 44',
             'interface 4444',
             'switchport trunk allowed vlan remove tag1',
             'interface 4444',
             'switchport trunk allowed vlan remove tag2'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_add_subports_on_trunk_no_subports(self, mock_exec):
        port_id = uuidutils.generate_uuid()
        parent_port = {
            'binding:profile': {
                'local_link_information': [
                    {
                        'switch_info': 'bar',
                        'port_id': 2222
                    }
                ]},
            'binding:vnic_type': 'baremetal',
            'id': port_id
        }
        subports = []
        self.switch.add_subports_on_trunk(parent_port, 44, subports=subports)
        mock_exec.assert_called_with(self.switch, [])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_add_subports_on_trunk_subports(self, mock_exec):
        port_id = uuidutils.generate_uuid()
        parent_port = {
            'binding:profile': {
                'local_link_information': [
                    {
                        'switch_info': 'bar',
                        'port_id': 2222
                    }
                ]},
            'binding:vnic_type': 'baremetal',
            'id': port_id
        }
        subports = [{"segmentation_id": "tag1"},
                    {"segmentation_id": "tag2"}]
        self.switch.add_subports_on_trunk(parent_port, 44, subports=subports)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 44',
             'switchport trunk allowed vlan add tag1',
             'interface 44',
             'switchport trunk allowed vlan add tag2'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_del_subports_on_trunk_no_subports(self, mock_exec):
        port_id = uuidutils.generate_uuid()
        parent_port = {
            'binding:profile': {
                'local_link_information': [
                    {
                        'switch_info': 'bar',
                        'port_id': 2222
                    }
                ]},
            'binding:vnic_type': 'baremetal',
            'id': port_id
        }
        subports = []
        self.switch.del_subports_on_trunk(parent_port, 44, subports=subports)
        mock_exec.assert_called_with(self.switch, [])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_del_subports_on_trunk_subports(self, mock_exec):
        port_id = uuidutils.generate_uuid()
        parent_port = {
            'binding:profile': {
                'local_link_information': [
                    {
                        'switch_info': 'bar',
                        'port_id': 2222
                    }
                ]},
            'binding:vnic_type': 'baremetal',
            'id': port_id
        }
        subports = [{"segmentation_id": "tag1"},
                    {"segmentation_id": "tag2"}]
        self.switch.del_subports_on_trunk(parent_port, 44, subports=subports)
        mock_exec.assert_called_with(
            self.switch,
            ['interface 44',
             'switchport trunk allowed vlan remove tag1',
             'interface 44',
             'switchport trunk allowed vlan remove tag2'])

    def test__parse_vlan_ports_with_ports(self):
        output = '''VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
100   VLAN0100                         active    Et1, Et2'''
        result = self.switch._parse_vlan_ports(output, 100)
        self.assertTrue(result)

    def test__parse_vlan_ports_without_ports(self):
        output = '''VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
100   VLAN0100                         active'''
        result = self.switch._parse_vlan_ports(output, 100)
        self.assertFalse(result)

    def test__parse_vlan_ports_vlan_not_found(self):
        output = '''VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
200   VLAN0200                         active    Et1'''
        result = self.switch._parse_vlan_ports(output, 100)
        self.assertFalse(result)

    def test__parse_vlan_vni_match(self):
        output = '''Vxlan1 is up, line protocol is up (connected)
  Hardware is Vxlan
  Source interface is Loopback1 and is active with 10.0.0.1
  Replication/Flood Mode is headend with Flood List Source: EVPN
  Remote MAC learning via EVPN
  VNI mapping to VLANs
  Static VLAN to VNI mapping is [100, 5000] [200, 6000]
  Dynamic VLAN to VNI mapping for 'evpn' is
    [300, 7000]'''
        result = self.switch._parse_vlan_vni(output, 100, 5000)
        self.assertTrue(result)

    def test__parse_vlan_vni_no_match(self):
        output = '''Vxlan1 is up, line protocol is up (connected)
  Hardware is Vxlan
  Source interface is Loopback1 and is active with 10.0.0.1
  Replication/Flood Mode is headend with Flood List Source: EVPN
  Remote MAC learning via EVPN
  VNI mapping to VLANs
  Static VLAN to VNI mapping is [100, 5000] [200, 6000]
  Dynamic VLAN to VNI mapping for 'evpn' is
    [300, 7000]'''
        result = self.switch._parse_vlan_vni(output, 100, 9999)
        self.assertFalse(result)

    def test__parse_vlan_vni_vlan_not_found(self):
        output = '''Vxlan1 is up, line protocol is up (connected)
  Hardware is Vxlan
  Source interface is Loopback1 and is active with 10.0.0.1
  Replication/Flood Mode is headend with Flood List Source: EVPN
  Remote MAC learning via EVPN
  VNI mapping to VLANs
  Static VLAN to VNI mapping is [100, 5000] [200, 6000]
  Dynamic VLAN to VNI mapping for 'evpn' is
    [300, 7000]'''
        result = self.switch._parse_vlan_vni(output, 400, 5000)
        self.assertFalse(result)

    # Configuration Tests

    def test_init_default_vxlan_config(self):
        """Test __init__ with default VXLAN configuration."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.vxlan_interface, 'Vxlan1')
        self.assertIsNone(switch.bgp_asn)

    def test_init_custom_ngs_vxlan_interface(self):
        """Test __init__ with custom ngs_vxlan_interface."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.vxlan_interface, 'Vxlan2')

    @mock.patch('networking_generic_switch.devices.'
                'netmiko_devices.arista.LOG', autospec=True)
    def test_init_deprecated_vxlan_interface(self, mock_log):
        """Test __init__ with deprecated vxlan_interface parameter."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.vxlan_interface, 'Vxlan2')
        # Verify vxlan_interface was removed from config to avoid
        # passing to Netmiko
        self.assertNotIn('vxlan_interface', switch.config)
        # Verify deprecation warning was logged
        mock_log.warning.assert_called_once()
        self.assertIn('deprecated', mock_log.warning.call_args[0][0])

    def test_init_ngs_vxlan_interface_takes_precedence(self):
        """Test ngs_vxlan_interface takes precedence."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_vxlan_interface': 'Vxlan3',
            'vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.vxlan_interface, 'Vxlan3')

    def test_init_with_bgp_asn(self):
        """Test __init__ with BGP ASN configuration."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.bgp_asn, '65000')

    def test_init_with_custom_route_target(self):
        """Test __init__ with custom route-target configuration."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_evpn_route_target': '65000:100'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.evpn_route_target, '65000:100')

    def test_init_default_route_target(self):
        """Test __init__ with default route-target."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.evpn_route_target, 'auto')

    # EVPN Plug/Unplug Tests

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network(self, mock_exec):
        """Test plug_switch_to_network with default route-target."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan1', 'vxlan vlan 100 vni 10100'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_custom_interface(self, mock_exec):
        """Test plug_switch_to_network with custom VXLAN interface."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan2', 'vxlan vlan 100 vni 10100'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_custom_route_target(self, mock_exec):
        """Test plug_switch_to_network with custom route-target."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_evpn_route_target': '65000:100'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target both 65000:100',
             'interface Vxlan1', 'vxlan vlan 100 vni 10100'])

    def test_plug_switch_to_network_without_bgp_asn(self):
        """Test plug_switch_to_network fails without BGP ASN."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        self.assertRaises(exc.GenericSwitchNetmikoConfigError,
                          switch.plug_switch_to_network, 10100, 100)

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_unplug_switch_from_network(self, mock_exec):
        """Test unplug_switch_from_network with BGP EVPN."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000'
        }
        switch = arista.AristaEos(device_cfg)
        switch.unplug_switch_from_network(10100, 100)
        mock_exec.assert_called_with(
            switch,
            ['interface Vxlan1', 'no vxlan vlan 100 vni 10100',
             'router bgp 65000', 'no vlan 100'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_unplug_switch_from_network_custom_interface(self, mock_exec):
        """Test unplug_switch_from_network with custom VXLAN interface."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        switch.unplug_switch_from_network(10100, 100)
        mock_exec.assert_called_with(
            switch,
            ['interface Vxlan2', 'no vxlan vlan 100 vni 10100',
             'router bgp 65000', 'no vlan 100'])

    def test_unplug_switch_from_network_without_bgp_asn(self):
        """Test unplug_switch_from_network fails without BGP ASN."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        self.assertRaises(exc.GenericSwitchNetmikoConfigError,
                          switch.unplug_switch_from_network, 10100, 100)

    # Multicast BUM replication tests

    def test_init_multicast_config(self):
        """Test __init__ with multicast BUM replication configuration."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_base': '239.1.1.0',
            'ngs_bgp_asn': '65000'
        }
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.bum_replication_mode, 'multicast')
        self.assertEqual(switch.mcast_group_base, '239.1.1.0')

    def test_init_default_bum_replication_mode(self):
        """Test __init__ defaults to ingress-replication mode."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        self.assertEqual(switch.bum_replication_mode,
                         'ingress-replication')
        self.assertIsNone(switch.mcast_group_base)

    def test_get_multicast_group(self):
        """Test _get_multicast_group calculates correct addresses."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_base': '239.1.1.0'
        }
        switch = arista.AristaEos(device_cfg)

        # VNI 10100 % 256 = 116 -> 239.1.1.116
        self.assertEqual(switch._get_multicast_group(10100), '239.1.1.116')

        # VNI 10200 % 256 = 216 -> 239.1.1.216
        self.assertEqual(switch._get_multicast_group(10200), '239.1.1.216')

        # VNI 5000 % 256 = 136 -> 239.1.1.136
        self.assertEqual(switch._get_multicast_group(5000), '239.1.1.136')

    def test_get_multicast_group_without_base_raises_error(self):
        """Test _get_multicast_group raises error without base config."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bum_replication_mode': 'multicast'
        }
        switch = arista.AristaEos(device_cfg)

        self.assertRaises(
            exc.GenericSwitchNetmikoConfigError,
            switch._get_multicast_group,
            10100
        )

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_with_multicast(self, mock_exec):
        """Test plug_switch_to_network uses multicast flood vtep."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_base': '239.1.1.0'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)

        # VNI 10100 % 256 = 116, so mcast group is 239.1.1.116
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan1', 'vxlan vlan 100 vni 10100',
             'interface Vxlan1', 'vxlan vlan 100 flood vtep 239.1.1.116'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_multicast_custom_interface(
            self, mock_exec):
        """Test multicast mode with custom VXLAN interface."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_base': '239.2.2.0',
            'vxlan_interface': 'Vxlan2'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(5000, 50)

        # VNI 5000 % 256 = 136, so mcast group is 239.2.2.136
        mock_exec.assert_called_with(
            switch,
            ['vlan 50', 'exit', 'router bgp 65000', 'vlan 50', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan2', 'vxlan vlan 50 vni 5000',
             'interface Vxlan2', 'vxlan vlan 50 flood vtep 239.2.2.136'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_with_explicit_mcast_map(self, mock_exec):
        """Test plug_switch_to_network uses explicit mapping."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_map': '10100:239.99.99.99'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)

        # Should use explicit mapping instead of calculation
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan1', 'vxlan vlan 100 vni 10100',
             'interface Vxlan1', 'vxlan vlan 100 flood vtep 239.99.99.99'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_switch_to_network_ingress_replication_default(
            self, mock_exec):
        """Test plug_switch_to_network ingress-replication has no extra cmd."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'ingress-replication'
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_switch_to_network(10100, 100)

        # Should NOT have flood vtep command
        mock_exec.assert_called_with(
            switch,
            ['vlan 100', 'exit', 'router bgp 65000', 'vlan 100', 'rd auto',
             'redistribute learned',
             'route-target export auto 65000',
             'route-target import auto 65000',
             'interface Vxlan1', 'vxlan vlan 100 vni 10100'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_unplug_switch_from_network_with_multicast(self, mock_exec):
        """Test unplug_switch_from_network removes multicast flood vtep."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'multicast',
            'ngs_mcast_group_base': '239.1.1.0'
        }
        switch = arista.AristaEos(device_cfg)
        switch.unplug_switch_from_network(10100, 100)

        mock_exec.assert_called_with(
            switch,
            ['interface Vxlan1', 'no vxlan vlan 100 flood vtep',
             'interface Vxlan1', 'no vxlan vlan 100 vni 10100',
             'router bgp 65000', 'no vlan 100'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_unplug_switch_from_network_ingress_replication(self, mock_exec):
        """Test unplug_switch_from_network in ingress-replication mode."""
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_bgp_asn': '65000',
            'ngs_bum_replication_mode': 'ingress-replication'
        }
        switch = arista.AristaEos(device_cfg)
        switch.unplug_switch_from_network(10100, 100)

        # Should NOT have flood vtep removal command
        mock_exec.assert_called_with(
            switch,
            ['interface Vxlan1', 'no vxlan vlan 100 vni 10100',
             'router bgp 65000', 'no vlan 100'])

    def test_parse_vlan_vni_with_multicast_flood(self):
        """Test _parse_vlan_vni detects VNI with multicast flood."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """Vxlan1 is up, line protocol is up (connected)
  Hardware is Vxlan
  Source interface is Loopback1 and is active with 10.0.0.1
  Static VLAN to VNI mapping is [100, 10100]
  VLAN 100 flood VTEP 239.1.1.116
"""
        self.assertTrue(switch._parse_vlan_vni(output, 100, 10100))

    def test_check_output_invalid_input_error(self):
        """Test check_output detects '% Invalid input' error."""
        output = """router bgp 65000
vlan 100
rd auto
route-target both auto
% Invalid input
"""
        self.assertRaisesRegex(exc.GenericSwitchNetmikoConfigError,
                               "switch configuration operation failed",
                               self.switch.check_output, output, 'plug vni')

    def test_check_output_incomplete_command_error(self):
        """Test check_output detects '% Incomplete command' error."""
        output = """router bgp 65000
vlan 100
route-target both
% Incomplete command
"""
        self.assertRaisesRegex(exc.GenericSwitchNetmikoConfigError,
                               "switch configuration operation failed",
                               self.switch.check_output, output, 'plug vni')

    def test_check_output_vlan_vni_conflict_error(self):
        """Test check_output detects VLAN/VNI mapping conflict."""
        output = """interface Vxlan1
vxlan vlan 104 vni 988
% VLAN 105 is already mapped to VNI 988
"""
        self.assertRaisesRegex(exc.GenericSwitchNetmikoConfigError,
                               "switch configuration operation failed",
                               self.switch.check_output, output, 'plug vni')

    def test_send_config_set_verifies_each_line(self):
        net_connect = mock.MagicMock()
        net_connect.send_config_set.return_value = 'fake output'

        output = self.switch.send_config_set(net_connect,
                                             ['interface Ethernet1'])

        self.assertEqual('fake output', output)
        net_connect.enable.assert_called_once_with()
        net_connect.send_config_set.assert_called_once_with(
            config_commands=['interface Ethernet1'], cmd_verify=True,
            error_pattern=('% Invalid input|% Incomplete command|'
                           r'% VLAN \d+ is already mapped to VNI \d+'))

    def test_send_config_set_rejected_line(self):
        net_connect = mock.MagicMock()
        net_connect.send_config_set.side_effect = (
            arista.netmiko_exc.ConfigInvalidException(
                'Invalid input detected at command: bogus'))

        self.assertRaises(exc.GenericSwitchNetmikoConfigError,
                          self.switch.send_config_set, net_connect,
                          ['interface Ethernet1', 'bogus'])

    @mock.patch.object(netmiko, 'ConnectHandler', autospec=True)
    @mock.patch.object(arista.AristaEos, 'save_configuration',
                       autospec=True)
    def test_rejected_line_is_not_saved(self, save_mock, m_conn_handler):
        net_connect = mock.MagicMock(netmiko.base_connection.BaseConnection)
        net_connect.send_config_set.side_effect = (
            arista.netmiko_exc.ConfigInvalidException(
                'Invalid input detected at command: bogus'))
        m_conn_handler.return_value = net_connect

        self.assertRaises(exc.GenericSwitchNetmikoConfigError,
                          self.switch.send_commands_to_device,
                          ['interface Ethernet1', 'bogus'])
        save_mock.assert_not_called()

    def test_error_pattern_matches_eos_errors(self):
        error_pattern = '|'.join(
            p.pattern for p in self.switch.ERROR_MSG_PATTERNS)
        self.assertRegex('switchport bogus\n% Invalid input (at token 1)\n',
                         error_pattern)
        self.assertNotRegex(
            'interface Ethernet1\nswitch(config-if-Et1)#', error_pattern)

    def test_parse_vlan_ports_with_physical_ports(self):
        """Test _parse_vlan_ports detects physical ports."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active    Et1, Et2
"""
        self.assertTrue(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_with_only_vxlan_interface(self):
        """Test _parse_vlan_ports ignores VXLAN interface (bug #2146507)."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        # This is the bug scenario: VLAN has VNI mapping but no physical ports
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active    Vx1
"""
        # Should return False because Vx1 is not a physical port
        self.assertFalse(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_with_vxlan1_interface(self):
        """Test _parse_vlan_ports ignores Vxlan1 interface."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active    Vxlan1
"""
        # Should return False because Vxlan1 is not a physical port
        self.assertFalse(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_with_mixed_ports_and_vxlan(self):
        """Test _parse_vlan_ports detects physical ports with VXLAN present."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active    Et1, Et2, Vx1
"""
        # Should return True because Et1 and Et2 are physical ports
        self.assertTrue(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_with_no_ports(self):
        """Test _parse_vlan_ports with VLAN having no ports."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active
"""
        self.assertFalse(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_vlan_not_found(self):
        """Test _parse_vlan_ports when VLAN doesn't exist."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
100   VLAN0100                         active    Et1
"""
        # VLAN 105 not in output
        self.assertFalse(switch._parse_vlan_ports(output, 105))

    def test_parse_vlan_ports_empty_output(self):
        """Test _parse_vlan_ports with empty output."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)
        output = ""
        self.assertFalse(switch._parse_vlan_ports(output, 105))

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch._get_connection', autospec=True)
    def test_vlan_has_ports_with_only_vxlan(self, mock_conn):
        """Test vlan_has_ports returns False when only VXLAN interface."""
        device_cfg = {'device_type': 'netmiko_arista_eos'}
        switch = arista.AristaEos(device_cfg)

        mock_net_connect = mock.MagicMock()
        output = """VLAN  Name                             Status    Ports
----- -------------------------------- --------- ------
105   VLAN0105                         active    Vx1
"""
        mock_net_connect.send_command.return_value = output
        mock_conn.return_value.__enter__.return_value = mock_net_connect

        result = switch.vlan_has_ports(105)

        self.assertFalse(result)
        mock_net_connect.send_command.assert_called_once_with(
            'show vlan id 105 configured-ports')

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_plug_port_to_network_with_mtu(self, mock_exec):
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_manage_mtu': True,
            'ngs_port_default_mtu': '1500',
        }
        switch = arista.AristaEos(device_cfg)
        switch.plug_port_to_network(3333, 33, mtu=9000)
        mock_exec.assert_called_with(
            switch,
            ['interface 3333', 'switchport mode access',
             'switchport access vlan 33',
             'interface 3333', 'mtu 9000'])

    @mock.patch('networking_generic_switch.devices.netmiko_devices.'
                'NetmikoSwitch.send_commands_to_device',
                return_value='', autospec=True)
    def test_delete_port_resets_mtu(self, mock_exec):
        device_cfg = {
            'device_type': 'netmiko_arista_eos',
            'ngs_manage_mtu': True,
            'ngs_port_default_mtu': '1500',
        }
        switch = arista.AristaEos(device_cfg)
        switch.delete_port(3333, 33)
        mock_exec.assert_called_with(
            switch,
            ['interface 3333', 'no switchport access vlan 33',
             'no switchport mode trunk',
             'switchport trunk allowed vlan none',
             'interface 3333', 'mtu 1500'])

    def test_max_vlans_per_port(self):
        # Conservative floor; Arista platforms support 128, 256 or 512
        # VLANs per port depending on the ASIC.
        self.assertEqual(128, self.switch.MAX_VLANS_PER_PORT)
