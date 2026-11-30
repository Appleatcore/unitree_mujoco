"""Create the A2 MuJoCo scene from LeoLab's URDF and existing meshes."""

import argparse
from pathlib import Path
import subprocess
import tempfile
import xml.etree.ElementTree as ET


LEGS = ("FR", "FL", "RR", "RL")
JOINT_TYPES = ("hip", "thigh", "calf")
JOINTS = tuple(f"{leg}_{joint}_joint" for leg in LEGS for joint in JOINT_TYPES)
NOMINAL_POSE = dict(zip(JOINTS, (0.0, 0.8, -1.5) * len(LEGS)))


def convert_urdf(urdf_path, compiler):
    robot = ET.parse(urdf_path).getroot()
    limits = {
        joint.get("name"): float(joint.find("limit").get("effort"))
        for joint in robot.findall("joint")
        if joint.get("name") in JOINTS
    }
    if robot.get("name") != "a2" or set(limits) != set(JOINTS):
        raise ValueError("Expected LeoLab's 12-joint Unitree A2 URDF")
    for mesh in robot.iter("mesh"):
        mesh.set("filename", str((urdf_path.parent / mesh.get("filename")).resolve(strict=True)))
    ET.SubElement(
        ET.SubElement(robot, "mujoco"),
        "compiler",
        {"discardvisual": "false", "strippath": "false", "fusestatic": "false"},
    )
    ET.SubElement(robot, "link", name="world")
    floating = ET.SubElement(robot, "joint", name="floating_base_joint", type="floating")
    ET.SubElement(floating, "parent", link="world")
    ET.SubElement(floating, "child", link="base_link")

    with tempfile.TemporaryDirectory(prefix="unitree-a2-urdf-") as work:
        urdf = Path(work) / "a2.urdf"
        converted = Path(work) / "a2.xml"
        ET.ElementTree(robot).write(urdf, encoding="utf-8")
        subprocess.run([compiler, urdf, converted], check=True)
        return ET.parse(converted), limits


def add_terrain(root, terrain_scene):
    world = root.find("worldbody")
    if terrain_scene is not None:
        terrain = ET.parse(terrain_scene).getroot()
        root.extend(terrain.findall("statistic") + terrain.findall("visual"))
        root.find("asset").extend(terrain.findall("asset/*"))
        world.extend(terrain.findall("worldbody/light") + terrain.findall("worldbody/geom"))
        return

    ET.SubElement(world, "light", pos="0 0 4", dir="0 0 -1", diffuse="0.8 0.8 0.8")
    ET.SubElement(world, "geom", name="floor", type="plane", size="10 10 0.1", group="0",
                  contype="1", conaffinity="2", friction="0.8 0.02 0.001", rgba="0.32 0.38 0.42 1")
    ET.SubElement(world, "geom", name="low_step", type="box", pos="0 0.58 0.03", size="0.65 0.12 0.03",
                  group="0", contype="1", conaffinity="2", friction="0.8 0.02 0.001", rgba="0.60 0.47 0.32 1")


def add_scene(model, limits, terrain_scene):
    root = model.getroot()
    root.set("model", "A2 StepIt Sim2Sim")
    ET.SubElement(root, "option", timestep="0.002", integrator="implicitfast")
    ET.SubElement(ET.SubElement(root, "extension"), "plugin", plugin="mujoco.sensor.ray_caster")
    world = root.find("worldbody")
    base = world.find("body[@name='base_link']")
    for geom in base.iter("geom"):
        geom.set("group", "1")
        if geom.get("contype") != "0":
            geom.set("contype", "2")
            geom.set("conaffinity", "1")
            geom.set("friction", "0.8 0.02 0.001")
    joint_order = []
    for joint in base.iter("joint"):
        name = joint.get("name")
        if name in JOINTS:
            joint_order.append(name)
            joint.set("frictionloss", "0.05")
    if set(joint_order) != set(JOINTS) or len(joint_order) != 12:
        raise ValueError("Unexpected actuator joints in the converted model")

    ET.SubElement(base, "site", name="imu", size="0.01")
    ET.SubElement(base, "camera", name="radar", pos="0 0 2.0", quat="1 0 0 0")
    add_terrain(root, terrain_scene)

    actuators = ET.SubElement(root, "actuator")
    sensors = ET.SubElement(root, "sensor")
    for joint in JOINTS:
        limit = limits[joint]
        ET.SubElement(actuators, "motor", name=joint, joint=joint, ctrlrange=f"{-limit:g} {limit:g}")
    for sensor in ("jointpos", "jointvel", "jointactuatorfrc"):
        for joint in JOINTS:
            ET.SubElement(sensors, sensor, name=f"{joint}_{sensor}", joint=joint)
    ET.SubElement(sensors, "framequat", name="imu_quat", objtype="site", objname="imu")
    ET.SubElement(sensors, "gyro", name="imu_gyro", site="imu")
    ET.SubElement(sensors, "accelerometer", name="imu_acc", site="imu")
    ET.SubElement(sensors, "framepos", name="frame_pos", objtype="site", objname="imu")
    ET.SubElement(sensors, "framelinvel", name="frame_vel", objtype="site", objname="imu")
    scan = ET.SubElement(sensors, "plugin", name="height_scan", plugin="mujoco.sensor.ray_caster",
                         objtype="camera", objname="radar")
    for key, value in {
        "resolution": "0.05",
        "size": "1.4 1.8",
        "dis_range": "0.05 5.0",
        "type": "yaw",
        "sensor_data_types": "pos_w",
        "geomgroup": "1 0 0 0 0 0",
        "n_step_update": "10",
        "num_thread": "4",
    }.items():
        ET.SubElement(scan, "config", key=key, value=value)
    pose = [0, 0, 0.42, 1, 0, 0, 0, *(NOMINAL_POSE[joint] for joint in joint_order)]
    ET.SubElement(ET.SubElement(root, "keyframe"), "key", name="isaaclab_default",
                  qpos=" ".join(str(value) for value in pose))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--urdf", required=True, type=Path)
    parser.add_argument("--compiler", required=True, type=Path, help="MuJoCo's bin/compile")
    parser.add_argument("--terrain-scene", type=Path, help="MJCF scene with inline static terrain")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    model, limits = convert_urdf(args.urdf.resolve(strict=True), args.compiler.resolve(strict=True))
    add_scene(model, limits, args.terrain_scene)
    args.output.parent.mkdir(parents=True, exist_ok=True)
    ET.indent(model, space="  ")
    model.write(args.output, encoding="utf-8", xml_declaration=True)
    print(f"A2 scene: {args.output.resolve()}")


if __name__ == "__main__":
    main()
