
CREATE   PROCEDURE pgtranspile_test.usp_ProcessarFechamento
    @DataInicial DATE,
    @DataFinal DATE,
    @Usuario NVARCHAR(100),

    @LoteID INT OUTPUT,
    @QtdProcessados INT OUTPUT,
    @QtdRejeitados INT OUTPUT,
    @ValorTotalProcessado DECIMAL(18,2) OUTPUT
AS
BEGIN
    SET NOCOUNT ON;
    SET XACT_ABORT ON;

    DECLARE
        @PedidoID INT,
        @ClienteID INT,
        @Valido BIT,
        @Mensagem NVARCHAR(4000),
        @TotalPedido DECIMAL(18,2),
        @TotalPago DECIMAL(18,2),
        @Indice INT,
        @TotalFila INT,
        @ClienteAtual INT,
        @LinhasAtualizadas INT;

    SET @LoteID = 0;
    SET @QtdProcessados = 0;
    SET @QtdRejeitados = 0;
    SET @ValorTotalProcessado = 0;

    IF @DataInicial IS NULL OR @DataFinal IS NULL
        THROW 50001, 'As datas do fechamento são obrigatórias.', 1;

    IF @DataInicial > @DataFinal
        THROW 50002, 'A data inicial não pode ser maior que a data final.', 1;

    BEGIN TRY

        BEGIN TRANSACTION;

        -- 1. Criação do lote
        INSERT INTO pgtranspile_test.LotesFechamento (
            DataInicial,
            DataFinal,
            UsuarioExecucao,
            Status
        )
        VALUES (
            @DataInicial,
            @DataFinal,
            @Usuario,
            'PROCESSANDO'
        );

        SET @LoteID = CONVERT(INT, SCOPE_IDENTITY());

        -- 2. Montagem da fila temporária
        IF OBJECT_ID('tempdb..#FilaPedidos') IS NOT NULL
            DROP TABLE #FilaPedidos;

        SELECT
            ROW_NUMBER() OVER (
                ORDER BY P.DataPedido, P.PedidoID
            ) AS Sequencia,
            P.PedidoID,
            P.ClienteID
        INTO #FilaPedidos
        FROM pgtranspile_test.Pedidos P
        WHERE P.DataPedido BETWEEN @DataInicial AND @DataFinal
          AND P.Status IN ('APROVADO', 'PAGO');

        SELECT @TotalFila = COUNT(*)
        FROM #FilaPedidos;

        SET @Indice = 1;

        -- 3. Processamento sequencial dos pedidos
        WHILE @Indice <= @TotalFila
        BEGIN

            SELECT
                @PedidoID = PedidoID,
                @ClienteID = ClienteID
            FROM #FilaPedidos
            WHERE Sequencia = @Indice;

            SET @Valido = 0;
            SET @Mensagem = '';

            -- 4. Chamada da primeira procedure auxiliar
            EXEC pgtranspile_test.usp_ValidarPedido
                @PedidoID = @PedidoID,
                @Valido = @Valido OUTPUT,
                @Mensagem = @Mensagem OUTPUT;

            IF @Valido = 1
            BEGIN

                -- Busca os valores consolidados na view
                SELECT
                    @TotalPedido = TotalPedido,
                    @TotalPago = TotalPago
                FROM pgtranspile_test.VW_ResumoPedidos
                WHERE PedidoID = @PedidoID;

                -- Atualiza o status do pedido
                UPDATE pgtranspile_test.Pedidos
                SET Status = 'PROCESSADO'
                WHERE PedidoID = @PedidoID;

                -- Registra o pedido no fechamento
                INSERT INTO pgtranspile_test.FechamentoPedidos (
                    LoteID,
                    PedidoID,
                    ClienteID,
                    ValorPedido,
                    ValorPago
                )
                VALUES (
                    @LoteID,
                    @PedidoID,
                    @ClienteID,
                    @TotalPedido,
                    @TotalPago
                );

                SET @QtdProcessados = @QtdProcessados + 1;

            END
            ELSE
            BEGIN

                -- Registra a rejeição
                INSERT INTO pgtranspile_test.ErrosFechamento (
                    LoteID,
                    PedidoID,
                    Mensagem
                )
                VALUES (
                    @LoteID,
                    @PedidoID,
                    @Mensagem
                );

                SET @QtdRejeitados = @QtdRejeitados + 1;

            END;

            SET @Indice = @Indice + 1;

        END;

        -- 5. Atualização dos indicadores dos clientes
        DECLARE ClientesCursor CURSOR LOCAL FAST_FORWARD FOR
            SELECT DISTINCT ClienteID
            FROM pgtranspile_test.FechamentoPedidos
            WHERE LoteID = @LoteID;

        OPEN ClientesCursor;

        FETCH NEXT FROM ClientesCursor INTO @ClienteAtual;

        WHILE @@FETCH_STATUS = 0
        BEGIN

            -- Chamada da segunda procedure auxiliar
            EXEC pgtranspile_test.usp_AtualizarIndicadoresCliente
                @ClienteID = @ClienteAtual,
                @LinhasAtualizadas = @LinhasAtualizadas OUTPUT;

            FETCH NEXT FROM ClientesCursor INTO @ClienteAtual;

        END;

        CLOSE ClientesCursor;
        DEALLOCATE ClientesCursor;

        -- 6. Ranking dos pedidos do lote
        ;WITH RankingPedidos AS (
            SELECT
                FechamentoID,
                ROW_NUMBER() OVER (
                    ORDER BY ValorPedido DESC, PedidoID ASC
                ) AS Posicao
            FROM pgtranspile_test.FechamentoPedidos
            WHERE LoteID = @LoteID
        )
        UPDATE FP
        SET FP.RankingLote = RP.Posicao
        FROM pgtranspile_test.FechamentoPedidos FP
        INNER JOIN RankingPedidos RP
            ON RP.FechamentoID = FP.FechamentoID;

        -- 7. Total financeiro do lote
        SELECT
            @ValorTotalProcessado = ISNULL(
                SUM(ValorPedido), 0
            )
        FROM pgtranspile_test.FechamentoPedidos
        WHERE LoteID = @LoteID;

        -- 8. Finalização do lote
        UPDATE pgtranspile_test.LotesFechamento
        SET
            Status = 'FINALIZADO',
            QuantidadeProcessados = @QtdProcessados,
            QuantidadeRejeitados = @QtdRejeitados,
            ValorTotal = @ValorTotalProcessado,
            DataFinalizacao = SYSDATETIME()
        WHERE LoteID = @LoteID;

        COMMIT TRANSACTION;

        -- 9. Resultado final
        SELECT
            LoteID,
            DataInicial,
            DataFinal,
            UsuarioExecucao,
            Status,
            QuantidadeProcessados,
            QuantidadeRejeitados,
            ValorTotal,
            DataFinalizacao
        FROM pgtranspile_test.LotesFechamento
        WHERE LoteID = @LoteID;

    END TRY
    BEGIN CATCH

        IF @@TRANCOUNT > 0
            ROLLBACK TRANSACTION;

        SET @LoteID = NULL;

        THROW;

    END CATCH;

END;
