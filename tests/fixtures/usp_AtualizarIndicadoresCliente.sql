
CREATE   PROCEDURE pgtranspile_test.usp_AtualizarIndicadoresCliente
    @ClienteID INT,
    @LinhasAtualizadas INT OUTPUT
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE
        @TotalCompras DECIMAL(18,2),
        @QuantidadePedidos INT;

    SELECT
        @TotalCompras = ISNULL(SUM(TotalPedido), 0),
        @QuantidadePedidos = COUNT(*)
    FROM pgtranspile_test.VW_ResumoPedidos
    WHERE ClienteID = @ClienteID
      AND Status IN ('PROCESSADO', 'PAGO');

    UPDATE pgtranspile_test.Clientes
    SET
        TotalCompras = @TotalCompras,
        QuantidadePedidos = @QuantidadePedidos,
        UltimaAtualizacao = SYSDATETIME()
    WHERE IdCliente = @ClienteID;

    SET @LinhasAtualizadas = @@ROWCOUNT;
END;
