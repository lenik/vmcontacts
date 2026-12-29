// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'package:flutter/material.dart';

import '../api.dart';
import '../models.dart';
import 'contact.dart';
import 'editor.dart';
import 'settings.dart';

class HomePage extends StatefulWidget {
  const HomePage({super.key, required this.initial});
  final Snapshot initial;
  @override
  State<HomePage> createState() => _HomePageState();
}

class _HomePageState extends State<HomePage> {
  late Snapshot snap;
  String groupId = '';
  String query = '';
  bool probing = false;

  @override
  void initState() {
    super.initState();
    snap = widget.initial;
  }

  List<Contact> get visible {
    var list = snap.contacts.where((c) => groupId == 'tmpl' ? c.template : !c.template).toList();
    if (groupId == 'fav') {
      list = list.where((c) => c.favorite).toList();
    } else if (groupId != 'tmpl' && groupId.isNotEmpty) {
      final ids = {groupId, ..._descendants(groupId)};
      list = list.where((c) => ids.contains(c.group)).toList();
    }
    if (query.trim().isNotEmpty) {
      final q = query.toLowerCase();
      list = list.where((c) {
        final blob = '${c.name} ${c.description} ${c.os} ${c.tags.join(' ')} ${c.publicIP} ${c.region}'.toLowerCase();
        return blob.contains(q);
      }).toList();
    }
    list.sort((a, b) {
      if (a.favorite != b.favorite) return a.favorite ? -1 : 1;
      return a.name.toLowerCase().compareTo(b.name.toLowerCase());
    });
    return list;
  }

  Set<String> _descendants(String id) {
    final out = <String>{};
    void walk(String p) {
      for (final g in snap.groups) {
        if (g.parent == p && out.add(g.id)) walk(g.id);
      }
    }
    walk(id);
    return out;
  }

  Future<void> _reload() async {
    final next = Snapshot.fromJson(await Core.instance.snapshot());
    if (mounted) setState(() => snap = next);
  }

  Future<void> _probe() async {
    setState(() => probing = true);
    try {
      await Core.instance.call('refresh');
      await _reload();
    } catch (e) {
      if (mounted) ScaffoldMessenger.of(context).showSnackBar(SnackBar(content: Text('$e')));
    } finally {
      if (mounted) setState(() => probing = false);
    }
  }

  @override
  Widget build(BuildContext context) {
    final items = visible;
    return Scaffold(
      appBar: AppBar(
        title: const Text('vmcontacts'),
        actions: [
          IconButton(onPressed: probing ? null : _probe, icon: probing ? const SizedBox(width: 18, height: 18, child: CircularProgressIndicator(strokeWidth: 2)) : const Icon(Icons.refresh)),
          IconButton(
            icon: const Icon(Icons.settings_outlined),
            onPressed: () async {
              final ok = await Navigator.of(context).push<bool>(
                MaterialPageRoute(builder: (_) => SettingsPage(settings: snap.settings)),
              );
              if (ok == true) _reload();
            },
          ),
        ],
      ),
      drawer: _GroupDrawer(
        groups: snap.groups,
        selected: groupId,
        onSelect: (id) { setState(() => groupId = id); Navigator.pop(context); },
      ),
      floatingActionButton: FloatingActionButton(
        onPressed: () async {
          final ok = await Navigator.of(context).push<bool>(MaterialPageRoute(builder: (_) => const EditorPage()));
          if (ok == true) _reload();
        },
        child: const Icon(Icons.add),
      ),
      body: Column(children: [
        Padding(
          padding: const EdgeInsets.fromLTRB(16, 8, 16, 4),
          child: TextField(
            decoration: const InputDecoration(prefixIcon: Icon(Icons.search), hintText: 'Search', border: OutlineInputBorder()),
            onChanged: (v) => setState(() => query = v),
          ),
        ),
        Expanded(
          child: RefreshIndicator(
            onRefresh: () async { await _probe(); },
            child: items.isEmpty
                ? ListView(children: const [SizedBox(height: 120), Center(child: Text('No contacts.'))])
                : ListView.builder(
                    itemCount: items.length,
                    itemBuilder: (ctx, i) {
                      final c = items[i];
                      return ListTile(
                        leading: _ContactIcon(os: c.os, state: c.state),
                        title: Text(c.name, style: TextStyle(
                          color: c.state == 'stopped' ? Colors.grey : null,
                        )),
                        subtitle: Text([
                          if (c.os.isNotEmpty) c.os,
                          if (c.publicIPs.isNotEmpty) c.publicIPs,
                          if (c.region.isNotEmpty) c.region,
                          if (c.latency > 0) '${c.latency.round()} ms',
                        ].join(' · ')),
                        trailing: c.favorite ? const Icon(Icons.star, size: 18) : null,
                        onTap: () async {
                          await Navigator.of(context).push(MaterialPageRoute(builder: (_) => ContactPage(id: c.id)));
                          _reload();
                        },
                      );
                    },
                  ),
          ),
        ),
      ]),
    );
  }
}

class _ContactIcon extends StatelessWidget {
  const _ContactIcon({required this.os, required this.state});
  final String os, state;
  @override
  Widget build(BuildContext context) {
    Widget icon = CircleAvatar(
      radius: 16,
      backgroundColor: Theme.of(context).colorScheme.surfaceContainerHighest,
      child: Text((os.isEmpty ? '?' : os[0]).toUpperCase(), style: const TextStyle(fontSize: 12)),
    );
    if (state == 'stopped') {
      icon = ColorFiltered(
        colorFilter: const ColorFilter.matrix(<double>[
          0.2126, 0.7152, 0.0722, 0, 0,
          0.2126, 0.7152, 0.0722, 0, 0,
          0.2126, 0.7152, 0.0722, 0, 0,
          0, 0, 0, 1, 0,
        ]),
        child: icon,
      );
    }
    if (state == 'offline') {
      icon = Opacity(opacity: 0.45, child: icon);
    }
    return icon;
  }
}

class _GroupDrawer extends StatelessWidget {
  const _GroupDrawer({required this.groups, required this.selected, required this.onSelect});
  final List<Group> groups;
  final String selected;
  final ValueChanged<String> onSelect;

  @override
  Widget build(BuildContext context) {
    final byParent = <String, List<Group>>{};
    for (final g in groups) {
      byParent.putIfAbsent(g.parent, () => []).add(g);
    }
    for (final list in byParent.values) {
      list.sort((a, b) => a.name.toLowerCase().compareTo(b.name.toLowerCase()));
    }
    final tiles = <Widget>[
      ListTile(leading: const Icon(Icons.apps), title: const Text('All'), selected: selected == '', onTap: () => onSelect('')),
      ListTile(leading: const Icon(Icons.star_outline), title: const Text('Favorites'), selected: selected == 'fav', onTap: () => onSelect('fav')),
      ListTile(leading: const Icon(Icons.copy_outlined), title: const Text('Templates'), selected: selected == 'tmpl', onTap: () => onSelect('tmpl')),
      const Divider(),
    ];
    void walk(String parent, int depth) {
      for (final g in byParent[parent] ?? []) {
        tiles.add(ListTile(
          contentPadding: EdgeInsets.only(left: 16.0 + depth * 16, right: 16),
          title: Text(g.name),
          selected: selected == g.id,
          onTap: () => onSelect(g.id),
        ));
        walk(g.id, depth + 1);
      }
    }
    walk('', 0);
    return Drawer(child: ListView(children: [const DrawerHeader(child: Text('Groups', style: TextStyle(fontSize: 20))), ...tiles]));
  }
}
