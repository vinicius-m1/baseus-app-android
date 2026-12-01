package org.baseus;

import android.bluetooth.BluetoothGatt;
import android.bluetooth.BluetoothGattCallback;
import android.bluetooth.BluetoothGattCharacteristic;
import android.bluetooth.BluetoothGattDescriptor;

/**
 * Subclasses Android's BluetoothGattCallback (an abstract class) and forwards every
 * event across {@link GattEvents}, which the Python side can implement with pyjnius.
 *
 * Only the two-argument {@code onCharacteristicChanged} is overridden: it is the form
 * every supported Android version dispatches, and the value is read from the
 * characteristic rather than passed in the Android 13 three-argument form.
 */
public class GattBridge extends BluetoothGattCallback {

    private final GattEvents events;

    public GattBridge(GattEvents events) {
        this.events = events;
    }

    @Override
    public void onConnectionStateChange(BluetoothGatt gatt, int status, int newState) {
        events.onConnectionState(status, newState);
    }

    @Override
    public void onServicesDiscovered(BluetoothGatt gatt, int status) {
        events.onServicesDiscovered(status);
    }

    @Override
    public void onCharacteristicChanged(BluetoothGatt gatt, BluetoothGattCharacteristic characteristic) {
        byte[] value = characteristic.getValue();
        events.onNotification(value != null ? value : new byte[0]);
    }

    @Override
    public void onCharacteristicWrite(BluetoothGatt gatt, BluetoothGattCharacteristic characteristic, int status) {
        events.onWriteComplete(status);
    }

    @Override
    public void onDescriptorWrite(BluetoothGatt gatt, BluetoothGattDescriptor descriptor, int status) {
        events.onWriteComplete(status);
    }

    @Override
    public void onMtuChanged(BluetoothGatt gatt, int mtu, int status) {
        events.onMtuChanged(mtu, status);
    }
}