
CREATE   PROCEDURE pgtranspile_test.usp_ValidarPedido
    @PedidoID INT,
    @Valido BIT OUTPUT,
    @Mensagem NVARCHAR(4000) OUTPUT
AS
BEGIN
    SET NOCOUNT ON;

    DECLARE
        @Status NVARCHAR(30),
        @TotalItens DECIMAL(18,2),
        @TotalPago DECIMAL(18,2),
        @TotalPedido DECIMAL(18,2),
        @ClienteAtivo BIT;

    SET @Valido = 0;
    SET @Mensagem = '';

    SELECT
        @Status = Status,
        @TotalItens = TotalItens,
        @TotalPago = TotalPago,
        @TotalPedido = TotalPedido,
        @ClienteAtivo = ClienteAtivo
    FROM pgtranspile_test.VW_ResumoPedidos
    WHERE PedidoID = @PedidoID;

    IF @@ROWCOUNT = 0
    BEGIN
        SET @Mensagem = 'Pedido não encontrado.';
        RETURN;
    END;

    IF @Status NOT IN ('APROVADO', 'PAGO')
    BEGIN
        SET @Mensagem = 'Status do pedido não permite processamento.';
        RETURN;
    END;

    IF @ClienteAtivo = 0
    BEGIN
        SET @Mensagem = 'Cliente inativo.';
        RETURN;
    END;

    IF @TotalItens <= 0
    BEGIN
        SET @Mensagem = 'Pedido sem itens válidos.';
        RETURN;
    END;

    IF @TotalPago < @TotalPedido
    BEGIN
        SET @Mensagem = 'Pagamento insuficiente.';
        RETURN;
    END;

    SET @Valido = 1;
    SET @Mensagem = 'Pedido validado com sucesso.';
END;
