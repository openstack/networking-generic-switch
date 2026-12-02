================================================
Cisco NDFC (Nexus Dashboard Fabric Controller)
================================================

.. warning::

   **HIGHLY EXPERIMENTAL**: The Cisco NDFC driver is in early development
   and should be considered experimental. It has **NOT** been extensively
   tested in production environments.

   * Modern NDFC API implementation (``/api/v1/manage/*`` endpoints)
   * Stateless operations (always queries NDFC for current state)
   * Uses declarative network attachment model
   * Limited real-world deployment testing

   **Recommendation:** Thorough testing in non-production environments is
   **strongly recommended** before deployment.

The Cisco NDFC driver manages NX-OS switches through NDFC's REST API
instead of direct SSH access. This provides centralized fabric management,
audit trails, and policy-based configuration. NDFC handles all underlying
switch configuration including BGP EVPN, NVE interfaces, and VXLAN data
plane setup.

Prerequisites
=============

* NDFC instance managing your VXLAN BGP EVPN fabric
* NDFC user account with permissions to manage networks and interfaces
* Switches added to NDFC fabric inventory
* For VXLAN: BGP EVPN configured in the fabric template
* Modern NDFC version supporting ``/api/v1/manage/*`` API endpoints

Configuration Parameters
========================

Required:

* ``device_type`` - Must be ``cisco_ndfc``
* ``host`` - NDFC hostname or IP address (the NDFC controller, not the
  managed switch)
* ``username`` - NDFC authentication username
* ``password`` - NDFC authentication password
* ``ndfc_fabric_name`` - NDFC fabric name (default: ``default``)

Switch identification:

The config section name (e.g. ``leaf01`` for ``[genericswitch:leaf01]``) must
match the switch hostname in NDFC. This aligns with the Ironic ``switch_info``
used to route ports to this section.

Optional:

* ``ndfc_switch_serial`` - Explicit switch serial number. When set, skips the
  hostname lookup (minor performance optimization).
* ``ndfc_switch_hostname`` - Override the hostname if it differs from the
  section name (rarely needed).
* ``ndfc_network_template`` - Network template (default:
  ``Default_Network_Universal``)
* ``ndfc_vrf`` - VRF name (default: ``default``)
* ``ndfc_interface_policy`` - Interface policy template (default:
  ``int_trunk_host``)
* ``port`` - NDFC HTTPS port (default: ``443``)
* ``ngs_verify_tls`` - Verify the NDFC TLS certificate (default: ``True``)
* ``ndfc_timeout`` - Request timeout in seconds (default: ``30``)
* ``ngs_max_connections`` - Session connection pool size (default: ``1``).
  The requests session is shared across all sections pointing at the same
  NDFC, so this bounds connections per controller, not per switch.

Multicast BUM Replication
=========================

NDFC fabrics typically manage BUM (Broadcast, Unknown unicast,
Multicast) replication mode at the fabric level. When the fabric is
configured for multicast BUM replication, NDFC automatically assigns
multicast groups from the fabric's multicast group subnet and
generates the appropriate NVE ``mcast-group`` configuration on each
switch.

The NGS NDFC driver supports the same ``ngs_bum_replication_mode``
and ``ngs_mcast_group_*`` parameters used by the Cisco NX-OS SSH
driver. These allow operators to explicitly pass multicast
configuration in the NDFC network creation payload for per-network
control:

* ``ngs_bum_replication_mode`` - Set to ``multicast`` to enable
  multicast BUM replication. When set, the driver passes
  ``enableIR: false`` and (optionally) ``mcastGroup`` to the NDFC
  network template. Default: ``ingress-replication`` (no multicast
  fields added to payload).

* ``ngs_mcast_group_base`` - Base ASM multicast group address for
  automatic derivation (e.g., ``239.1.1.0``). The multicast group
  for each VNI is calculated as ``base + (VNI % 256)``. If not set,
  NDFC uses its fabric-level default multicast group assignment.

* ``ngs_mcast_group_map`` - Explicit VNI-to-multicast-group
  mappings. Format: ``VNI:group, VNI:group``. Explicit mappings
  take precedence over automatic derivation from base.

* ``ngs_mcast_group_increment`` - Derivation method for calculating
  multicast groups from the base address (default:
  ``vni_last_octet``).

.. note::

   When ``ngs_bum_replication_mode`` is set to ``multicast`` but no
   ``ngs_mcast_group_base`` or ``ngs_mcast_group_map`` is
   configured, the driver sets ``enableIR: false`` in the NDFC
   payload but does not specify a multicast group. NDFC will use
   the fabric-level default multicast group assignment in this
   case.

   This differs from the Cisco NX-OS SSH driver, which requires an
   explicit group configuration and raises an error when none is
   set.

Known Limitations
=================

* Security groups are not currently implemented. Support for NDFC policies
  and contracts is planned for a future release.
* ``ngs_disable_inactive_ports`` - Not yet supported (modern NDFC
  API uses declarative network attachments without direct interface
  configuration)

Configuration Examples
======================

Basic NDFC configuration (ingress-replication, fabric defaults):

.. code-block:: ini

   [genericswitch:leaf01]
   device_type = cisco_ndfc
   host = ndfc.example.com
   username = admin
   password = secure_password
   ndfc_fabric_name = prod-vxlan-fabric
   ngs_physical_networks = datacenter1

The section name ``leaf01`` automatically becomes the switch hostname for NDFC
lookups.

NDFC with multicast BUM replication and automatic group derivation:

.. code-block:: ini

   [genericswitch:leaf01]
   device_type = cisco_ndfc
   host = ndfc.example.com
   username = admin
   password = secure_password
   ndfc_fabric_name = prod-vxlan-fabric
   ngs_physical_networks = datacenter1
   ngs_bum_replication_mode = multicast
   ngs_mcast_group_base = 239.1.1.0

NDFC with explicit multicast group mapping:

.. code-block:: ini

   [genericswitch:leaf02]
   device_type = cisco_ndfc
   host = ndfc.example.com
   username = admin
   password = secure_password
   ndfc_fabric_name = prod-vxlan-fabric
   ngs_physical_networks = datacenter1
   ngs_bum_replication_mode = multicast
   ngs_mcast_group_map = 10100:239.1.1.100, 10200:239.1.1.200
