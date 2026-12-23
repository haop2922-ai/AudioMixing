package com.audiomixing.app;

import android.content.Context;
import android.media.AudioDeviceInfo;
import android.media.AudioManager;
import android.media.AudioTrack;

/**
 * ★ 2.72：无线调试 REMOTE_SUBMIX 采音期间的「真实输出」路由。
 *
 * <p>系统只要有一个 REMOTE_SUBMIX 录音器在跑，就会把普通媒体输出（包括本应用自己的 AudioTrack）
 * 统一改道到 remote_submix 虚拟输出：扬声器/耳机没声音，而且我们自己的播放还会被助手再采一遍
 * 送回对端（回声）。真机实测：在 AudioTrack 上显式 {@code setPreferredDevice(真实输出)} 可以
 * 绕过 remote_submix；此时该音轨照常从扬声器/耳机出声，且不会被 REMOTE_SUBMIX 采到。
 */
final class RealOutput {

    private RealOutput() {
    }

    /**
     * @param preferSpeaker true = 有扬声器就选扬声器（域里「没戴耳机」外放）；
     *                      false = 有耳机/蓝牙/USB 就选它，否则扬声器
     */
    static boolean apply(Context ctx, AudioTrack track, boolean preferSpeaker) {
        if (ctx == null || track == null) {
            return false;
        }
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            if (am == null) {
                return false;
            }
            AudioDeviceInfo chosen = pick(am, preferSpeaker);
            if (chosen == null) {
                return false;
            }
            return track.setPreferredDevice(chosen);
        } catch (Throwable t) {
            return false;
        }
    }

    /** 当前应选的输出设备（取不到返回 null，调用方保持系统默认行为）。 */
    static AudioDeviceInfo pick(Context ctx, boolean preferSpeaker) {
        if (ctx == null) {
            return null;
        }
        try {
            AudioManager am = (AudioManager) ctx.getSystemService(Context.AUDIO_SERVICE);
            return am == null ? null : pick(am, preferSpeaker);
        } catch (Throwable t) {
            return null;
        }
    }

    private static AudioDeviceInfo pick(AudioManager am, boolean preferSpeaker) {
        AudioDeviceInfo speaker = null;
        AudioDeviceInfo external = null;
        AudioDeviceInfo[] devices = am.getDevices(AudioManager.GET_DEVICES_OUTPUTS);
        if (devices == null) {
            return null;
        }
        for (AudioDeviceInfo d : devices) {
            if (d == null) {
                continue;
            }
            int t = d.getType();
            if (t == AudioDeviceInfo.TYPE_BUILTIN_SPEAKER) {
                speaker = d;
            } else if (t == AudioDeviceInfo.TYPE_WIRED_HEADSET
                    || t == AudioDeviceInfo.TYPE_WIRED_HEADPHONES
                    || t == AudioDeviceInfo.TYPE_BLUETOOTH_A2DP
                    || t == AudioDeviceInfo.TYPE_BLUETOOTH_SCO
                    || t == AudioDeviceInfo.TYPE_USB_HEADSET
                    || t == AudioDeviceInfo.TYPE_USB_DEVICE
                    || t == AudioDeviceInfo.TYPE_BLE_HEADSET
                    || t == AudioDeviceInfo.TYPE_BLE_SPEAKER
                    || t == AudioDeviceInfo.TYPE_BLE_BROADCAST
                    || t == AudioDeviceInfo.TYPE_LINE_ANALOG) {
                external = d;
            }
        }
        if (preferSpeaker) {
            return speaker != null ? speaker : external;
        }
        return external != null ? external : speaker;
    }
}
