package app.stark.rokid.core;

/** Пакет .stark не читается или нарушает контракт формата; текст показывается сборщику как есть. */
public class StarkFormatException extends Exception {
    public StarkFormatException(String message) {
        super(message);
    }
}
