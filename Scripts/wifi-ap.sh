#!/bin/sh

youpi_update_setup_ap_profile() {
    nmcli connection modify YouPi-Setup connection.autoconnect yes \
        connection.autoconnect-priority -100 ipv4.method shared \
        ipv4.addresses 10.42.0.1/24 ipv6.method disabled \
        802-11-wireless.mode ap 802-11-wireless.band bg \
        802-11-wireless.ssid YouPi-Setup
}
