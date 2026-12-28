import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:vmcontacts/main.dart';

void main() {
  testWidgets('boots a MaterialApp', (tester) async {
    await tester.pumpWidget(const VmcApp());
    expect(find.byType(MaterialApp), findsOneWidget);
  });
}
