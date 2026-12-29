"""Два потоки черги, крок 2 — дані (див. 0002_two_flows): налаштування черги точки → обидва потоки."""

from django.db import migrations

SIDES = ("unloading", "loading")


def forwards(apps, schema_editor):
    Point = apps.get_model("points", "Point")
    Flow = apps.get_model("queues", "PointQueueSettings")
    Visit = apps.get_model("queues", "Visit")

    def copy_point(flow, p):
        flow.schedule = {}  # порожній графік потоку — як графік роботи точки
        flow.throughput_per_hour = p.throughput_per_hour
        flow.queue_mode = p.queue_mode
        flow.queue_required = p.queue_required

    old = {f.point_id: f for f in Flow.objects.all()}
    for p in Point.objects.all().iterator():
        base = old.get(p.pk)
        for side in SIDES:
            if base is not None and side == "unloading":
                flow = base
            else:
                flow = Flow(point_id=p.pk, side=side)
                if base is not None:
                    flow.late_tolerance_min = base.late_tolerance_min
                    flow.paused_at, flow.pause_reason = base.paused_at, base.pause_reason
                    flow.paused_by_id = base.paused_by_id
            flow.side = side
            copy_point(flow, p)
            flow.save()

    required = set(Point.objects.filter(queue_required=True, queue_mode="slots").values_list("pk", flat=True))
    Visit.objects.filter(late=True).update(idle_from_call=True)
    Visit.objects.filter(unbooked=True, point_id__in=required).update(idle_from_call=True)


def backwards(apps, schema_editor):
    Point = apps.get_model("points", "Point")
    Flow = apps.get_model("queues", "PointQueueSettings")
    for p in Point.objects.all().iterator():
        flows = {f.side: f for f in Flow.objects.filter(point_id=p.pk)}
        keep = flows.get("unloading") if p.use in ("unloading", "both") else flows.get("loading")
        keep = keep or flows.get("unloading") or flows.get("loading")
        if keep is None:
            continue
        Point.objects.filter(pk=p.pk).update(throughput_per_hour=keep.throughput_per_hour,
                                             queue_mode=keep.queue_mode, queue_required=keep.queue_required)
        Flow.objects.filter(point_id=p.pk).exclude(pk=keep.pk).delete()


class Migration(migrations.Migration):

    dependencies = [
        ("queues", "0002_two_flows"),
    ]

    operations = [
        migrations.RunPython(forwards, backwards),
    ]
