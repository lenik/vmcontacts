// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

class Endpoint {
  Endpoint({
    required this.protocol,
    required this.host,
    required this.port,
    required this.user,
    this.label = '',
    this.route = '',
  });

  final String protocol, host, user, label, route;
  final int port;

  factory Endpoint.fromJson(Map<String, dynamic> j) => Endpoint(
        protocol: (j['protocol'] ?? '').toString(),
        host: (j['host'] ?? '').toString(),
        port: (j['port'] as num?)?.toInt() ?? 0,
        user: (j['user'] ?? '').toString(),
        label: (j['label'] ?? '').toString(),
        route: (j['route'] ?? '').toString(),
      );

  Map<String, dynamic> toJson() => {
        'protocol': protocol,
        'host': host,
        'port': port,
        'user': user,
        'label': label,
        'route': route,
      };

  String get title => label.isNotEmpty ? label : protocol.toUpperCase();
}

class Contact {
  Contact({
    required this.id,
    required this.name,
    this.description = '',
    this.os = '',
    this.group = '',
    this.state = 'unknown',
    this.publicIP = '',
    this.favorite = false,
    this.template = false,
    this.stale = false,
    this.latency = 0,
    this.geo = const {},
    this.tags = const [],
    this.endpoints = const [],
    this.metadata = const {},
  });

  final String id, name, description, os, group, state, publicIP;
  final bool favorite, template, stale;
  final double latency;
  final Map<String, String> geo;
  final Map<String, String> metadata;
  final List<String> tags;
  final List<Endpoint> endpoints;

  factory Contact.fromJson(Map<String, dynamic> j) => Contact(
        id: (j['id'] ?? '').toString(),
        name: (j['name'] ?? '').toString(),
        description: (j['description'] ?? '').toString(),
        os: (j['os'] ?? '').toString(),
        group: (j['group'] ?? '').toString(),
        state: (j['state'] ?? 'unknown').toString(),
        publicIP: (j['public_ip'] ?? '').toString(),
        favorite: j['favorite'] == true,
        template: j['template'] == true,
        stale: j['stale'] == true,
        latency: (j['latency'] as num?)?.toDouble() ?? 0,
        geo: {
          for (final e in (j['geo'] as Map? ?? {}).entries) e.key.toString(): '${e.value}',
        },
        metadata: {
          for (final e in (j['metadata'] as Map? ?? {}).entries) e.key.toString(): '${e.value}',
        },
        tags: [for (final t in j['tags'] as List? ?? []) t.toString()],
        endpoints: [
          for (final e in j['endpoints'] as List? ?? [])
            if (e is Map) Endpoint.fromJson(Map<String, dynamic>.from(e)),
        ],
      );

  String get region => geo['city'] ?? geo['region'] ?? geo['country'] ?? '';

  String get publicIPs {
    final found = <String>[];
    void add(String raw) {
      for (final part in raw.split(RegExp(r'[,;\s]+'))) {
        final ip = part.trim();
        if (ip.isNotEmpty && !found.contains(ip)) found.add(ip);
      }
    }
    add(metadata['public_ips'] ?? '');
    add(publicIP);
    add(metadata['public_ip'] ?? '');
    return found.join(', ');
  }
}

class Group {
  Group({required this.id, required this.name, this.parent = '', this.icon = '', this.query = ''});
  final String id, name, parent, icon, query;
  factory Group.fromJson(Map<String, dynamic> j) => Group(
        id: (j['id'] ?? '').toString(),
        name: (j['name'] ?? '').toString(),
        parent: (j['parent'] ?? '').toString(),
        icon: (j['icon'] ?? '').toString(),
        query: (j['query'] ?? '').toString(),
      );
}

class Snapshot {
  Snapshot({required this.contacts, required this.groups, required this.settings, this.origin = ''});
  final List<Contact> contacts;
  final List<Group> groups;
  final Map<String, dynamic> settings;
  final String origin;

  factory Snapshot.fromJson(Map<String, dynamic> j) => Snapshot(
        contacts: [
          for (final c in j['contacts'] as List? ?? [])
            if (c is Map) Contact.fromJson(Map<String, dynamic>.from(c)),
        ],
        groups: [
          for (final g in j['groups'] as List? ?? [])
            if (g is Map) Group.fromJson(Map<String, dynamic>.from(g)),
        ],
        settings: Map<String, dynamic>.from(j['settings'] as Map? ?? {}),
        origin: (j['origin'] ?? '').toString(),
      );
}
