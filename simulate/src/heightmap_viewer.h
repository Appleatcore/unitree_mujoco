#pragma once

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <cstdio>
#include <cstring>
#include <memory>
#include <vector>

#include <mujoco/mujoco.h>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>

#include "glfw_adapter.h"

class HeightmapViewer : public mujoco::GlfwAdapter {
 public:
  void Enable(mjvScene& scene) {
    scene_ = &scene;
    node_ = rclcpp::Node::make_shared("heightmap_viewer");
    subscription_ = node_->create_subscription<sensor_msgs::msg::PointCloud2>(
        "/stepit/heightmap_samples", rclcpp::SensorDataQoS().keep_last(1),
        [this](sensor_msgs::msg::PointCloud2::ConstSharedPtr cloud) { UpdateSamples(*cloud); });
    executor_ = std::make_unique<rclcpp::executors::SingleThreadedExecutor>();
    executor_->add_node(node_);
    RCLCPP_INFO(node_->get_logger(), "Drawing A2 samples from /stepit/heightmap_samples");
  }

  bool EnsureContextSize() override {
    const bool resized = GlfwAdapter::EnsureContextSize();
    // The managed viewer calls this after rebuilding the scene and before rendering it.
    // Run the ROS callback here so samples and scene geometry stay on the render thread.
    if (executor_) {
      executor_->spin_some();
      DrawSamples();
    }
    return resized;
  }

 private:
  void UpdateSamples(const sensor_msgs::msg::PointCloud2& cloud) {
    points_.clear();
    if (cloud.header.frame_id != "world" || cloud.height != 1 || cloud.is_bigendian ||
        cloud.point_step < 3 * sizeof(float) || cloud.width > cloud.data.size() / cloud.point_step) {
      return;
    }

    constexpr std::array<const char*, 3> axes{"x", "y", "z"};
    std::array<std::size_t, 3> offsets;
    for (std::size_t axis = 0; axis < axes.size(); ++axis) {
      const auto field = std::find_if(cloud.fields.begin(), cloud.fields.end(),
                                      [&](const auto& field) { return field.name == axes[axis]; });
      if (field == cloud.fields.end() || field->datatype != sensor_msgs::msg::PointField::FLOAT32 ||
          field->count != 1 || field->offset > cloud.point_step - sizeof(float)) {
        return;
      }
      offsets[axis] = field->offset;
    }

    points_.resize(cloud.width);
    for (std::size_t index = 0; index < points_.size(); ++index) {
      const auto* point = cloud.data.data() + index * cloud.point_step;
      for (std::size_t axis = 0; axis < axes.size(); ++axis) {
        std::memcpy(&points_[index][axis], point + offsets[axis], sizeof(float));
      }
    }
    last_samples_ = std::chrono::steady_clock::now();
  }

  void DrawSamples() {
    if (std::chrono::steady_clock::now() - last_samples_ > std::chrono::milliseconds(500)) {
      return;
    }
    constexpr mjtNum size[] = {0.016, 0.016, 0.016};
    constexpr float red[] = {1.0F, 0.04F, 0.04F, 1.0F};
    for (std::size_t index = 0; index < points_.size() && scene_->ngeom < scene_->maxgeom; ++index) {
      const auto& [x, y, z] = points_[index];
      if (!std::isfinite(x) || !std::isfinite(y) || !std::isfinite(z)) {
        continue;
      }
      const mjtNum position[] = {x, y, z + 0.02};
      auto& geom = scene_->geoms[scene_->ngeom++];
      mjv_initGeom(&geom, mjGEOM_SPHERE, size, position, nullptr, red);
      geom.category = mjCAT_DECOR;
      geom.emission = 0.8F;
      // Mark the two sides of the first X-row boundary in the 17-by-13 grid.
      if (index == 0 || index + 1 == points_.size() ||
          (points_.size() == 221 && (index == 12 || index == 13))) {
        std::snprintf(geom.label, sizeof(geom.label), "%zu", index);
      }
    }
  }

  mjvScene* scene_ = nullptr;
  rclcpp::Node::SharedPtr node_;
  rclcpp::Subscription<sensor_msgs::msg::PointCloud2>::SharedPtr subscription_;
  std::unique_ptr<rclcpp::executors::SingleThreadedExecutor> executor_;
  std::vector<std::array<float, 3>> points_;
  std::chrono::steady_clock::time_point last_samples_{};
};
