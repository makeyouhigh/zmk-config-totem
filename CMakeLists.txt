# SPDX-License-Identifier: MIT
if(CONFIG_SHIELD_TOTEM_LEFT AND CONFIG_ZMK_BLE AND CONFIG_ZMK_SPLIT_ROLE_CENTRAL)
  target_sources(app PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/rdp/session.c)
  zephyr_link_options(-Wl,--wrap=zmk_hog_send_keyboard_report)
endif()
