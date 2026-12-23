-- Copyright 2026 The Chromium Authors
-- Use of this source code is governed by a BSD-style license that can be
-- found in the LICENSE file.

DROP VIEW IF EXISTS heap_android_sentinels;

CREATE VIEW heap_android_sentinels AS
WITH
  RECURSIVE
  animator_subclasses AS (
    SELECT
      id
    FROM heap_graph_class
    WHERE
      name = 'android.animation.Animator'
    UNION ALL
    SELECT
      hgc.id
    FROM heap_graph_class AS hgc
    JOIN animator_subclasses AS anim
      ON hgc.superclass_id = anim.id
  ),
  animator_listener_refs AS (
    SELECT
      r3.owned_id AS listener_id
    FROM heap_graph_object AS anim
    JOIN heap_graph_reference AS r1
      ON r1.owner_id = anim.id
      AND r1.field_name = 'android.animation.Animator.mListeners'
    JOIN heap_graph_reference AS r2
      ON r2.owner_id = r1.owned_id
      AND r2.field_name = 'java.util.ArrayList.elementData'
    JOIN heap_graph_reference AS r3
      ON r3.owner_id = r2.owned_id
    WHERE
      anim.reachable = 1
      AND anim.type_id IN (SELECT id FROM animator_subclasses)
      AND r3.owned_id IS NOT NULL
  )
SELECT
  (
    SELECT count(*)
    FROM heap_graph_object AS obj
    JOIN heap_graph_class AS cls
      ON obj.type_id = cls.id
    WHERE
      obj.reachable = 1
      AND cls.name = 'android.app.ActivityManager$AppStartInfoCallbackWrapper'
  ) AS app_start_info_callback_count,
  (
    SELECT count(*)
    FROM heap_graph_object AS obj
    JOIN heap_graph_class AS cls
      ON obj.type_id = cls.id
    WHERE
      obj.reachable = 1
      AND cls.name = 'android.view.ViewRootImpl$W'
  ) AS view_root_binder_count,
  (
    SELECT count(*)
    FROM animator_listener_refs
  ) AS animator_listener_count
WHERE
  EXISTS (SELECT 1 FROM heap_graph_object);
