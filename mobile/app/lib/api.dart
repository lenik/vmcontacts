// Copyright (C) 2026 Lenik <vmcontacts@bodz.net>
// SPDX-License-Identifier: AGPL-3.0-or-later

import 'dart:convert';
import 'dart:io';

import 'package:flutter/services.dart';
import 'package:http/http.dart' as http;
import 'package:path_provider/path_provider.dart';

const _channel = MethodChannel('vmcontacts/core');

class ApiException implements Exception {
  ApiException(this.message, {this.kind});
  final String message;
  final String? kind;
  @override
  String toString() => message;
}

class Core {
  Core._();
  static final Core instance = Core._();

  String origin = '';

  Future<String> start() async {
    if (origin.isNotEmpty) {
      return origin;
    }
    final dir = await getApplicationSupportDirectory();
    try {
      final started = await _channel.invokeMethod<String>('start', dir.path);
      if (started != null && started.isNotEmpty) {
        origin = started;
        return origin;
      }
    } on MissingPluginException {
      // Desktop/dev: talk to a separately launched Go listener.
    }
    final env = Platform.environment['VMCONTACTS_ORIGIN'];
    if (env != null && env.isNotEmpty) {
      origin = env;
      return origin;
    }
    origin = 'http://127.0.0.1:8787';
    return origin;
  }

  Future<dynamic> call(String op, [Object? args]) async {
    if (origin.isEmpty) {
      await start();
    }
    final resp = await http.post(
      Uri.parse('$origin/api'),
      headers: {'Content-Type': 'application/json'},
      body: jsonEncode({'op': op, 'args': args}),
    );
    final body = resp.body.isEmpty ? '{}' : resp.body;
    final decoded = jsonDecode(body);
    if (resp.statusCode >= 400) {
      if (decoded is Map && decoded['error'] != null) {
        throw ApiException(decoded['error'].toString(), kind: decoded['kind'] as String?);
      }
      throw ApiException('HTTP ${resp.statusCode}');
    }
    return decoded;
  }

  Future<Map<String, dynamic>> snapshot() async {
    final v = await call('snapshot');
    return Map<String, dynamic>.from(v as Map);
  }
}
