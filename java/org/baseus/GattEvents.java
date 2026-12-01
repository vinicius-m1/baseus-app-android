package org.baseus;

/**
 * The callback surface the Python side implements.
 *
 * This exists because {@code android.bluetooth.BluetoothGattCallback} is an abstract
 * *class*, not an interface, and {@code java.lang.reflect.Proxy} -- which is how
 * pyjnius's {@code PythonJavaClass} creates a Java object from a Python one -- can
 * only implement interfaces.  So the GATT callback is subclassed in Java
 * ({@link GattBridge}) and this interface is what actually reaches Python.
 *
 * Method names deliberately differ from the Android ones so a Java-visible method is
 * never mistaken for an impure override.
 */
public interface GattEvents {

    /** {@code onConnectionStateChange}: 0 is STATE_CONNECTED, 1 STATE_DISCONNECTED. */
    void onConnectionState(int status, int newState);

    /** {@code onServicesDiscovered}. */
    void onServicesDiscovered(int status);

    /** {@code onCharacteristicChanged}: the raw notification payload. */
    void onNotification(byte[] value);

    /** {@code onCharacteristicWrite}, or {@code onDescriptorWrite}. */
    void onWriteComplete(int status);

    /** {@code onDescriptorWrite}, tracked separately from characteristic writes. */
    void onDescriptorWrite(int status);

    /** {@code onMtuChanged}. */
    void onMtuChanged(int mtu, int status);
}